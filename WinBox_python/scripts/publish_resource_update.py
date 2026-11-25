"""只发布显式指定的资源或官方配置，不重新构建主程序。"""
import base64
import hashlib
import json
from datetime import datetime,timezone,timedelta
from pathlib import Path
from modules.app_update_services.catalog import parse_catalog,managed_path
from modules.app_update_services.manifest import canonical,parse_payload,version_key
from modules.app_update_services.planner import INPLACE_ROOTS,sha256_file
from scripts.app_update_catalog import compress_stream,official_config_snapshot,official_config_history_ids


def prepare(root,payload,previous,base_sha,scripts,notes,key,public,resources=(),official_config=False):
    """发布显式指定的可原地替换资源，可选携带当前官方配置快照；其他文件保持官方指纹。"""
    if version_key(payload["version"])[1] == 1:notes=""
    root=Path(root);revision=payload.get("resource_revision",0)+1
    folder=root/"build/app-update-publish"/("resources_"+payload["version"]+"_"+str(revision))
    folder.mkdir(parents=True,exist_ok=True)
    files={item["path"]:dict(item) for item in previous["files"]};objects={};changed=[]
    for name in list(scripts)+list(resources):
        relative=managed_path(name)
        root_name=relative.split("/",1)[0]
        if root_name not in INPLACE_ROOTS:
            raise ValueError("Resource-only publication is limited to in-place resource roots")
        path=root/relative
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to((root/root_name).resolve()):
            raise ValueError("Resource is missing or linked: "+relative)
        if path.suffix.lower()==".py":compile(path.read_bytes(),str(path),"exec")
        with path.open("rb") as source:metadata,artifact=compress_stream(source,folder/"blobs")
        if sha256_file(path)!=metadata["sha256"]:raise ValueError("Resource changed during publication preparation")
        if files.get(relative,{}).get("sha256")==metadata["sha256"]:continue
        files[relative]=dict(metadata,path=relative);objects[artifact["sha256"]]=artifact;changed.append(relative)
    catalog=dict(previous,files=sorted(files.values(),key=lambda item:item["path"]),resource_revision=revision)
    config_changed=False
    if official_config:
        configs=official_config_snapshot(root)
        ids=official_config_history_ids(previous,configs)
        old_configs=previous.get("official_configs") or {}
        old_ids=previous.get("official_config_ids") or {}
        config_changed=(canonical(configs),canonical(ids))!=(canonical(old_configs),canonical(old_ids))
        catalog["official_configs"]=configs;catalog["official_config_ids"]=ids
        if config_changed:catalog["config_revision"]=revision
    if not changed and not config_changed:return None
    timestamp=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    catalog['retired']=[]
    catalog['retired_candidates']=sorted((set(previous.get('retired',[]))|set(previous.get('retired_candidates',[])))-files.keys())
    catalog['retired_hashes']={path:sha for path,sha in previous.get('retired_hashes',{}).items() if path in catalog['retired_candidates']}
    from scripts.app_update_notes import clean_history
    catalog["history"]=clean_history(previous["history"])+[{"version":payload["version"],"resource_revision":revision,"notes":notes,"published_at":timestamp}]
    data=canonical(catalog);sha=hashlib.sha256(data).hexdigest();catalog_path=folder/(sha+".json");catalog_path.write_bytes(data)
    target=dict(payload,resource_revision=revision,notes=notes,published_at=timestamp,catalog_sha256=sha,catalog_size=len(data),
                catalog_url=payload["catalog_url"].split("/catalog/")[0]+"/catalog/"+sha+".json")
    parse_catalog(data,parse_payload(target))
    envelope={"payload":target,"signature":base64.b64encode(key.sign(canonical(target))).decode("ascii")}
    manifest=folder/"manifest.json";manifest.write_bytes(canonical(envelope))
    objects[sha]={"key":"catalog/"+sha+".json","path":str(catalog_path),"sha256":sha,"size":len(data)}
    job={"archive":None,"key":payload["url"].split("/files/",1)[1],"sha256":payload["sha256"],"size":payload["size"],
         "manifest":str(manifest),"publicKey":public,"base_sha256":base_sha,"objects":list(objects.values())}
    job["key"]="files/"+job["key"]
    job_path=folder/"publish-job.json";job_path.write_text(json.dumps(job,indent=2),encoding="utf-8")
    return job_path


def publish(scripts,notes_file,resources=(),official_config=False):
    """复用正式发布的密钥、上传与公网验证。"""
    from scripts import publish_app_update as owner
    from modules.app_update_services.trust import PUBLIC_KEY
    import ast
    payload,previous,base_sha=owner.read_previous()
    if not payload or not payload.get("catalog_url"):raise ValueError("Publish the first program version with file-catalog support before resource updates")
    current=next(n.value.value for n in ast.parse((owner.ROOT/"main.py").read_text(encoding="utf-8")).body
                 if isinstance(n,ast.Assign) and getattr(n.targets[0],"id","")=="APP_VERSION")
    if current!=payload["version"]:raise ValueError("Source program version differs from the published program; publish the program first")
    from scripts.app_update_notes import release_notes
    notes=release_notes(payload["version"], notes_file)
    key=owner.signing_key()
    if owner.public_key(key)!=PUBLIC_KEY:raise ValueError("Publisher signing key differs from compiled trust")
    job=prepare(owner.ROOT,payload,previous,base_sha,scripts,notes,key,PUBLIC_KEY,resources,official_config)
    if job is None:
        print("Selected resources and official configuration already match the signed public catalog; no redundant batch published")
        return 0
    print(owner.run_tool(["node","r2_publish.mjs","publish",str(job)],timeout=1200))
    owner.verify_public(job)
    from scripts.local_build_storage import finalize_local_publication
    try:
        print("Local temporary payload bytes reclaimed:", finalize_local_publication(owner.ROOT, job))
    except (OSError, ValueError) as error:
        print("Local temporary cleanup deferred:", type(error).__name__)
    return 0
