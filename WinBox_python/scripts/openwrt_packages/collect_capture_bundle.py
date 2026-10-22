"""Create the initial capture bundle from previously resolved profile receipts."""
import json
import hashlib
from pathlib import Path
import shutil
import sys
ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from scripts.openwrt_packages.collect_common_bundle import Collector
from scripts.openwrt_packages.common_bundle_support import HttpCache, json_bytes, closure
from modules.capture_services.openwrt.common_bundle_repository import validate_catalog
from modules.capture_services.openwrt.common_bundle_manifest import sha256_file

def main():
    """\u590d\u7528\u5df2\u4fdd\u5b58\u7684\u6293\u5305\u4f9d\u8d56\u7ed3\u679c\uff0c\u53ea\u4e0b\u8f7d\u65b0\u6587\u4ef6\u5e76\u72ec\u7acb\u6253\u5305\u3002"""
    baseline=ROOT/"build/common-offline-20261020"
    destination=ROOT/"build/capture-offline-20261020"
    task=Collector(destination,8,"capture")
    if (destination/"inventory.json").is_file():
        inventory=json.loads((destination/"inventory.json").read_text(encoding="utf-8"))
    else:
        source=json.loads((baseline/"capture-delta/inventory.json").read_text(encoding="utf-8"))
        common=json.loads((baseline/"inventory.json").read_text(encoding="utf-8"))
        if source["errors"] or len(source["capture_profiles"])!=len(common["profiles"]):raise ValueError("Incomplete saved capture inventory")
        identities={(p["release"],p["target"],p["architecture"]):p for p in common["profiles"]}
        profiles=[]
        extra_graphs={}
        if source["capture_roots"] != ["aircrack-ng", "hcxdumptool", "reaver"]:
            raise ValueError("Unexpected saved capture roots")
        for capture in source["capture_profiles"]:
            p=dict(capture)
            old=identities[(p["release"],p["target"],p["architecture"])]
            if p["package_manager"]!=old["package_manager"]:raise ValueError("Identity mismatch")
            key=(p["release"],p["architecture"])
            if key not in extra_graphs:
                metadata=json.loads((baseline/"metadata"/p["release"]/(p["architecture"]+".json")).read_text(encoding="utf-8"))
                extra_graphs[key]=closure(p["packages"]+old["packages"]+metadata["rows"],["iw","ip-tiny"])
            extras,firmware=extra_graphs[key]
            packages={r["name"]:r for r in p["packages"]}
            for row in extras:
                if row["name"] in packages and packages[row["name"]]["sha256"]!=row["sha256"]:
                    raise ValueError("Additional network dependencies disagree with saved capture graph")
                packages[row["name"]]=row
            p["packages"]=list(packages.values())
            p["roots"]=sorted(task.spec.roots)
            p["firmware_required"]=sorted(set(p["firmware_required"])|set(firmware))
            for row in p["packages"]:
                existing=baseline/"bundle"/"objects"/row["sha256"]
                if existing.is_file():task.put(existing.read_bytes(),row["filename"])
            p.update(status="index-verified",target_family=old.get("target_family",old["target"]),
                     indexes=old["indexes"] if p["package_manager"]=="apk" else [])
            for row in p["indexes"]:
                original=baseline/"bundle"/row["blob"]
                if sha256_file(original)!=row["sha256"]:raise ValueError("Saved index fingerprint mismatch")
                task.put(original.read_bytes(),row["filename"])
            profiles.append(p)
        inventory=dict(schema_version=1,purpose=task.spec.catalog_purpose,releases=common["releases"],
                       targets=common["targets"],roots=sorted(task.spec.roots),profiles=profiles,errors=[],
                       previous_common_graphs_recomputed=0,previous_capture_graphs_recomputed=0)
        (destination/"inventory.json").write_bytes(json_bytes(inventory))
    # Use the existing HTTP cache; do not download previously cached official responses again.
    task.http=HttpCache(baseline/"http-cache",task.stop)
    failures=task.fetch_packages(inventory)
    if failures:raise ValueError("Capture object downloads failed; retain inventory to resume")
    report=task.finish(inventory,failures)
    raw=(destination/"bundle/catalog.json").read_bytes()
    catalog=json.loads(raw);objects=validate_catalog(catalog,"capture")
    coverage=json.loads((ROOT/"scripts/openwrt_packages/common_bundle_coverage.json").read_text(encoding="utf-8"))
    profiles=inventory["profiles"]
    if coverage["profiles_verified"]!=len(profiles):raise ValueError("Profile coverage mismatch")
    coverage.update(scope="capture-router-tools",roots=sorted(task.spec.roots),catalog_sha256=__import__("hashlib").sha256(raw).hexdigest(),
                    profiles_verified=len(profiles),objects_verified=len(objects),
                    identity_evidence="common_bundle_coverage.json; identical release/target/architecture triples")
    (ROOT/"scripts/openwrt_packages/capture_bundle_coverage.json").write_bytes(json_bytes(coverage))
    out=ROOT/"dist/openwrt_capture";out.mkdir(parents=True,exist_ok=True)
    archive=Path(report["zip_path"]);delivery=out/archive.name
    shutil.copyfile(archive,delivery)
    if sha256_file(delivery)!=report["zip_sha256"]:raise ValueError("Delivery ZIP copy differs")
    report.update(zip_path=str(delivery),previous_common_graphs_recomputed=0,previous_capture_graphs_recomputed=0)
    (out/(archive.stem+".report.json")).write_bytes(json_bytes(report))
    print(json.dumps(report),flush=True)

if __name__=="__main__":main()
