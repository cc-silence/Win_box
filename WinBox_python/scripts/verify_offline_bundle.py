"""Verify a published bundle through the actual client URL, without a router."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from threading import Event
ROOT=Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from modules.capture_services.openwrt.common_bundle_download import download_bundle
from modules.capture_services.openwrt.common_bundle_repository import CommonBundleRepository
from modules.capture_services.openwrt.common_bundle_manifest import verify_bundle_manifest
from modules.capture_services.openwrt.dependency_resolution import InstalledPackages
from modules.capture_services.openwrt.apk_offline import ApkOfflineInstaller
from scripts.openwrt_packages.common_bundle_support import json_bytes

def main():
    """\u4ece\u5ba2\u6237\u7aef\u771f\u5b9e\u5165\u53e3\u4e0b\u8f7d\u3001\u9a8c\u7b7e\u548c\u5c55\u5f00\uff0c\u53ea\u6a21\u62df\u4f20\u5305\u4e0d\u8fde\u8bbe\u5907\u3002"""
    parser=argparse.ArgumentParser();parser.add_argument("--kind",choices=("common","capture"),required=True)
    args=parser.parse_args();kind=args.kind
    root=ROOT/"build/offline-public-smoke"/kind
    result=download_bundle(Event(),lambda value:None,lambda text,level:print(text,flush=True),root=root,kind=kind)
    repository=CommonBundleRepository(root,kind=kind)
    if not repository._load():raise ValueError("Published repository cannot be opened")
    needed="tmux" if kind=="common" else "aircrack-ng"
    format_checks=[]
    for pm in ("opkg","apk"):
        profile=next(p for p in repository.catalog["profiles"] if p["package_manager"]==pm)
        local=root/"install-smoke"/pm
        if pm=="opkg":
            paths=repository.ipk_paths(profile,[needed],InstalledPackages({name:"device-provided" for name in profile["firmware_required"]}),local)
            if not paths or not all(p.suffix==".ipk" and p.is_file() for p in paths):raise ValueError("Local IPK materialization failed")
            format_checks.append(dict(package_manager=pm,files=len(paths)))
        else:
            commands=[];uploads=[]
            plan="\n".join("(%d/%d) Installing %s (%s)"%(i,len(profile["packages"]),r["name"],r["version"]) for i,r in enumerate(profile["packages"],1))
            def stage(name,command,*_):
                commands.append((name,command));return plan if name=="apk_simulate_plan" else "OK:"
            def upload(src,dst):
                if not Path(src).is_file():raise ValueError("Local APK upload source is absent")
                uploads.append(dst)
            installer=ApkOfflineInstaller(stage,uploader=upload,fetch=lambda *_:(_ for _ in ()).throw(AssertionError("Offline path attempted network")))
            planned=installer.install_local([needed],profile,repository,local,Event())
            if not planned or any("apk --no-network add" not in c for name,c in commands if name in ("apk_simulate_plan","apk_install")):raise ValueError("Local APK smoke failed")
            format_checks.append(dict(package_manager=pm,files=len(planned),index_uploads=4))
    state_path=ROOT/("scripts/openwrt_packages/"+kind+"_bundle_state.json")
    state=json.loads(state_path.read_text(encoding="utf-8"))
    if result["sha256"]!=state["archive_sha256"]:raise ValueError("Public channel differs from approved archive")
    state.update(publication_status="published-and-client-verified",public_verified_at=datetime.now(timezone.utc).isoformat(),
                 public_client_test=dict(profiles=result["profiles"],signature_verified=True,all_objects_verified=True,
                                         installation_smoke=format_checks,live_router_tested=False))
    state_path.write_bytes(json_bytes(state))
    (root/"verification-report.json").write_bytes(json_bytes(dict(complete=True,kind=kind,**result,installation_smoke=format_checks,live_router_tested=False)))
    print(json.dumps(dict(complete=True,kind=kind,sha256=result["sha256"],profiles=result["profiles"],format_checks=format_checks)),flush=True)

if __name__=="__main__":
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):stream.reconfigure(encoding="utf-8",errors="backslashreplace")
    main()
