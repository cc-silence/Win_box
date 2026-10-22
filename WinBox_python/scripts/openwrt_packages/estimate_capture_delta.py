"""Estimate only the new capture dependency graph from the completed local store."""
import argparse
import json
from pathlib import Path
from .common_bundle_support import closure, parse_feed, hash_table
import hashlib

CAPTURE_ROOTS=("aircrack-ng","hcxdumptool","reaver")


def estimate(store):
    """\u4ec5\u8ba1\u7b97\u65b0\u589e\u6293\u5305\u6839\u4f9d\u8d56\uff0c\u590d\u7528\u5df2\u4fdd\u5b58\u7684\u7d22\u5f15\u548c\u65e7\u5305\u6307\u7eb9\u3002"""
    store=Path(store)
    inventory=json.loads((store/"inventory.json").read_text(encoding="utf-8"))
    previous=json.loads((store/"delivery-report.json").read_text(encoding="utf-8"))
    known={r["sha256"] for p in inventory["profiles"] for r in p["packages"]+p["indexes"]}
    cache={}
    profiles=[];errors=[];all_capture={};new_objects={}
    for p in inventory["profiles"]:
        key=(p["release"],p["architecture"])
        if key not in cache:
            metadata=store/"metadata"/p["release"]/(p["architecture"]+".json")
            rows=json.loads(metadata.read_text(encoding="utf-8"))["rows"]
            try:
                selected,provided=closure(rows,CAPTURE_ROOTS)
                cache[key]=(selected,provided)
            except ValueError:
                cache[key]=None
        selected=cache[key]
        if selected is None:
            # Only target-specific missing dependencies require this saved target index.
            target=next(r for r in p["indexes"] if r["feed"]=="target")
            raw=(store/"bundle"/target["blob"]).read_bytes()
            base=target["url"].rsplit("/",1)[0]
            apk=p["package_manager"]=="apk"
            sums=None
            if apk:
                url=base.removesuffix("/packages")+"/sha256sums"
                raw_sums=(store/"http-cache"/hashlib.sha256(url.encode()).hexdigest()).read_bytes()
                sums={"target/"+k.removeprefix("packages/"):v for k,v in hash_table(raw_sums).items() if k.startswith("packages/")}
            rows=parse_feed(raw,"target",base,apk,sums)+json.loads((store/"metadata"/p["release"]/(p["architecture"]+".json")).read_text(encoding="utf-8"))["rows"]
            try:selected=closure(rows,CAPTURE_ROOTS)
            except ValueError as exc:
                errors.append(dict(release=p["release"],target=p["target"],reason=str(exc)));continue
        selected,provided=selected
        for row in selected:
            all_capture.setdefault(row["sha256"],row)
            if row["sha256"] not in known:new_objects.setdefault(row["sha256"],row)
        profiles.append(dict(release=p["release"],target=p["target"],architecture=p["architecture"],
                             package_manager=p["package_manager"],roots=list(CAPTURE_ROOTS),
                             packages=selected,firmware_required=provided))
    delta=sum(r["size"] for r in new_objects.values())
    result=dict(schema=1,status="size-estimate-only",baseline_zip_bytes=previous["zip_bytes"],
                capture_roots=list(CAPTURE_ROOTS),profiles=len(profiles),errors=errors,
                cached_index_groups_used=len(cache),previous_common_graphs_recomputed=0,
                capture_unique_packages=len(all_capture),additional_unique_packages=len(new_objects),
                additional_package_bytes=delta,estimated_combined_zip_bytes=previous["zip_bytes"]+delta,
                additional_objects=list(new_objects.values()),capture_profiles=profiles)
    path=store/"capture-delta"
    path.mkdir(exist_ok=True)
    (path/"inventory.json").write_text(json.dumps(result,ensure_ascii=True,separators=(",",":"))+"\n",encoding="utf-8")
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--store",type=Path,required=True);args=parser.parse_args()
    result=estimate(args.store)
    print(json.dumps({k:v for k,v in result.items() if k not in ("additional_objects","capture_profiles")}),flush=True)
