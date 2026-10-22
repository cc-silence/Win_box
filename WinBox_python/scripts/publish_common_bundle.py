"""Publish independently signed common-tool resources, preserving app releases."""
import argparse
import base64
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from modules.app_update_services.manifest import canonical
from modules.app_update_services.trust import PUBLIC_KEY
from modules.capture_services.openwrt.bundle_specs import bundle_spec
from modules.capture_services.openwrt.common_bundle_manifest import GATEWAY, verify_bundle_manifest, sha256_file
from modules.capture_services.openwrt.common_bundle_repository import validate_catalog
from scripts.publish_app_update import signing_key, public_key, run_tool, wrangler
from scripts.openwrt_packages.common_bundle_support import json_bytes


def prepare(archive, kind="common"):
    """\u5148\u6838\u5bf9\u578b\u53f7\u8986\u76d6\u548c\u5df2\u9a8c\u8bc1\u8d44\u6e90\uff0c\u518d\u751f\u6210\u72ec\u7acb\u7b7e\u540d\u53d1\u5e03\u4efb\u52a1\u3002"""
    spec=bundle_spec(kind)
    archive=Path(archive).resolve()
    sha=sha256_file(archive)
    coverage_path=ROOT/("scripts/openwrt_packages/"+kind+"_bundle_coverage.json")
    coverage=json.loads(coverage_path.read_text(encoding="utf-8"))
    with zipfile.ZipFile(archive) as z:
        raw=z.read("catalog.json")
        catalog=json.loads(raw)
        objects=validate_catalog(catalog,kind)
        if coverage["catalog_sha256"]!=hashlib.sha256(raw).hexdigest():
            raise ValueError("Device coverage evidence belongs to a different catalog")
        if coverage["profiles_verified"]!=len(catalog["profiles"]) or coverage["objects_verified"]!=len(objects):
            raise ValueError("Coverage verification is incomplete")
        if set(z.namelist())!={"catalog.json"}|{"objects/"+s for s in objects}:
            raise ValueError("Offline archive has missing or unexpected entries")
        # Reuse the completed archive audit, but bind it to the entire ZIP fingerprint.
        approved=ROOT/("dist/openwrt_"+kind)/(archive.stem+".report.json")
        report=json.loads(approved.read_text(encoding="utf-8"))
        if not report.get("complete") or report["zip_sha256"]!=sha or report["zip_bytes"]!=archive.stat().st_size:
            raise ValueError("Offline ZIP differs from the completed verification report")
    folder=ROOT/("build/"+kind+"-offline-publish")/sha
    folder.mkdir(parents=True,exist_ok=True)
    manifest=folder/"manifest.json"
    if manifest.is_file():
        payload=verify_bundle_manifest(manifest.read_bytes(),kind=kind)
        if payload["sha256"]!=sha:raise ValueError("Publication retry has mismatched archive")
    else:
        payload=dict(schema=1,product="WinBox",purpose=spec.purpose,
                     revision=datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d%H%M%S"),
                     sha256=sha,size=archive.stat().st_size,filename=archive.name,
                     catalog_sha256=hashlib.sha256(raw).hexdigest(),catalog_size=len(raw),
                     unpacked_size=len(raw)+sum(r["size"] for r in objects.values()),
                     profiles=len(catalog["profiles"]),releases=catalog["releases"],
                     architectures=sorted({p["architecture"] for p in catalog["profiles"]}),
                     published_at=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
                     url=GATEWAY+"/offline/"+spec.namespace+"/files/"+sha+"/"+archive.name)
        key=signing_key()
        if public_key(key)!=PUBLIC_KEY:raise ValueError("Publisher signing key differs from compiled trust root")
        envelope=dict(payload=payload,signature=base64.b64encode(key.sign(canonical(payload))).decode())
        raw_manifest=canonical(envelope)
        verify_bundle_manifest(raw_manifest,kind=kind)
        manifest.write_bytes(raw_manifest)
    job=dict(archive=str(archive),manifest=str(manifest),sha256=sha,size=archive.stat().st_size,
             key="offline/"+spec.namespace+"/files/"+sha+"/"+archive.name,publicKey=PUBLIC_KEY)
    path=folder/"publish-job.json";path.write_bytes(json_bytes(job))
    registry_path=ROOT/("scripts/openwrt_packages/"+kind+"_bundle_state.json")
    previous=json.loads(registry_path.read_text(encoding="utf-8")) if registry_path.exists() else {}
    registry=dict(schema=1,purpose=spec.catalog_purpose,work_store="build/"+kind+"-offline-20261020",
                  inventory="build/"+kind+"-offline-20261020/inventory.json",
                  completed_profiles="build/"+kind+"-offline-20261020/completed_profiles",
                  coverage="scripts/openwrt_packages/"+kind+"_bundle_coverage.json",
                  archive=str(archive.relative_to(ROOT)).replace("\\","/"),
                  archive_sha256=sha,archive_size=archive.stat().st_size,
                  catalog_sha256=payload["catalog_sha256"],profile_count=len(catalog["profiles"]),
                  releases=catalog["releases"],target_families=catalog["targets"],
                  architectures=payload["architectures"],unique_package_count=report["unique_packages"],
                  unique_object_count=len(objects),manifest_url=GATEWAY+"/offline/"+spec.namespace+"/manifest",
                  immutable_manifest_url=GATEWAY+"/offline/"+spec.namespace+"/manifests/"+sha+".json",
                  publication_status=previous.get("publication_status","prepared") if previous.get("archive_sha256")==sha else "prepared",
                  publisher_job=str(path.relative_to(ROOT)).replace("\\","/"),
                  model_count=len(coverage["models"]),
                  profiles=[dict(release=p["release"],target=p["target"],family=p.get("target_family",p["target"]),
                                 architecture=p["architecture"],package_manager=p["package_manager"]) for p in catalog["profiles"]])
    registry_path.write_text(json.dumps(registry,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    return path,registry_path


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--archive",type=Path,required=True)
    parser.add_argument("--kind",choices=("common","capture"),default="common")
    parser.add_argument("--deploy",action="store_true")
    parser.add_argument("--publish",action="store_true")
    args=parser.parse_args()
    job,state=prepare(args.archive,args.kind)
    print("Prepared independent signed offline bundle: "+str(job),flush=True)
    if args.deploy:
        print("Deploying read-only gateway routes",flush=True)
        print(wrangler("deploy"),flush=True)
    if args.publish:
        print("Publishing offline resources; application channels will not be changed",flush=True)
        run_tool(["node","offline_publish.mjs",str(job)],timeout=1200,interactive=True)
        registry=json.loads(state.read_text(encoding="utf-8"))
        registry["publication_status"]="uploaded-r2"
        state.write_text(json.dumps(registry,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
        print("R2 publication completed; public-client verification still required",flush=True)


if __name__=="__main__":
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):stream.reconfigure(encoding="utf-8",errors="backslashreplace")
    main()
