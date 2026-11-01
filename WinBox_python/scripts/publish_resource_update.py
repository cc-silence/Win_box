"""\u53ea\u53d1\u5e03\u6307\u5b9a\u811a\u672c\u8d44\u6e90\uff0c\u4e0d\u91cd\u65b0\u6784\u5efa\u4e3b\u7a0b\u5e8f\u3002"""
import base64
import hashlib
import json
from datetime import datetime,timezone,timedelta
from pathlib import Path
from modules.app_update_services.catalog import parse_catalog,managed_path
from modules.app_update_services.manifest import canonical,parse_payload,version_key
from modules.app_update_services.planner import sha256_file
from scripts.app_update_catalog import compress_stream


def prepare(root,payload,previous,base_sha,scripts,notes,key,public):
    """\u4ec5\u5141\u8bb8\u663e\u5f0f\u6307\u5b9a user_scripts \u8d44\u6e90\uff0c\u5176\u4ed6\u6587\u4ef6\u4fdd\u6301\u5b98\u65b9\u6307\u7eb9\u3002"""
    if version_key(payload["version"])[1] == 1:notes=""
    root=Path(root);revision=payload.get("resource_revision",0)+1
    folder=root/"build/app-update-publish"/("resources_"+payload["version"]+"_"+str(revision))
    folder.mkdir(parents=True,exist_ok=True)
    files={item["path"]:dict(item) for item in previous["files"]};objects={};changed=[]
    for name in scripts:
        relative=managed_path(name)
        if not relative.startswith("user_scripts/"):raise ValueError("Resource-only publication is limited to explicitly named user_scripts files")
        path=root/relative
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to((root/"user_scripts").resolve()):
            raise ValueError("Script resource is missing or linked: "+relative)
        if path.suffix.lower()==".py":compile(path.read_bytes(),str(path),"exec")
        with path.open("rb") as source:metadata,artifact=compress_stream(source,folder/"blobs")
        if sha256_file(path)!=metadata["sha256"]:raise ValueError("Script changed during publication preparation")
        if files.get(relative,{}).get("sha256")==metadata["sha256"]:continue
        files[relative]=dict(metadata,path=relative);objects[artifact["sha256"]]=artifact;changed.append(relative)
    if not changed:return None
    timestamp=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    catalog=dict(previous,files=sorted(files.values(),key=lambda item:item["path"]),resource_revision=revision)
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


def publish(scripts,notes_file):
    """\u590d\u7528\u6b63\u5f0f\u53d1\u5e03\u7684\u5bc6\u94a5\u3001\u4e0a\u4f20\u4e0e\u516c\u7f51\u9a8c\u8bc1\u3002"""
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
    job=prepare(owner.ROOT,payload,previous,base_sha,scripts,notes,key,PUBLIC_KEY)
    if job is None:
        print("Selected scripts already match the signed public catalog; no redundant resource batch published")
        return 0
    print(owner.run_tool(["node","r2_publish.mjs","publish",str(job)],timeout=1200))
    owner.verify_public(job)
    from scripts.local_build_storage import finalize_local_publication
    try:
        print("Local temporary payload bytes reclaimed:", finalize_local_publication(owner.ROOT, job))
    except (OSError, ValueError) as error:
        print("Local temporary cleanup deferred:", type(error).__name__)
    return 0
