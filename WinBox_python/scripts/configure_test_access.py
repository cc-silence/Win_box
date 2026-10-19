"""\u914d\u7f6e\u670d\u52a1\u7aef\u5185\u6d4b\u7801\uff0c\u9a8c\u8bc1\u516c\u7f51\u5206\u6d41\u540e\u4fdd\u5b58\u53d1\u5e03\u673a\u51ed\u636e\u3002"""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def main():
    """\u4ece\u9690\u85cf\u8f93\u5165\u6216\u6807\u51c6\u8f93\u5165\u63a5\u6536\u5185\u6d4b\u7801\uff0c\u4e0d\u5728\u65e5\u5fd7\u4e2d\u8f93\u51fa\u3002"""
    parser=argparse.ArgumentParser();parser.add_argument("--stdin",action="store_true");args=parser.parse_args()
    from modules.platform_services.app_update_access import normalize_code,save_code
    from scripts.publish_app_update import GATEWAY,run_tool,publisher_environment,CHANNEL
    code=normalize_code(sys.stdin.readline().strip() if args.stdin else getpass.getpass("Testing code: "))
    if not code:raise ValueError("Testing code cannot be empty")
    digest=hashlib.sha256(code.encode("ascii")).hexdigest()
    entry=GATEWAY/"node_modules/wrangler/bin/wrangler.js"
    environment=publisher_environment();environment["npm_config_prefix"]=str(GATEWAY)
    result=subprocess.run(["node",str(entry),"secret","put","TEST_CODE_SHA256"],input=digest+"\n",
                          cwd=GATEWAY,env=environment,capture_output=True,text=True,encoding="utf-8",
                          timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        output=(result.stdout or "")+(result.stderr or "")
        for name in ("AWS_ACCESS_KEY_ID","AWS_SECRET_ACCESS_KEY","CLOUDFLARE_API_TOKEN"):
            if environment.get(name):output=output.replace(environment[name],"[redacted]")
        raise RuntimeError(output[-6000:] or "Cloudflare test-code provisioning failed")
    print("Testing-code hash stored in Cloudflare secret binding",flush=True)
    print(run_tool(["node",str(entry),"deploy"],timeout=180),flush=True)
    import requests
    from modules.app_update_services.manifest import verify_manifest
    from modules.app_update_services.trust import PUBLIC_KEY
    from modules.network_policy import allowed_channels
    config=json.loads(CHANNEL.read_text(encoding="utf-8"));mode=config.get("network_mode","auto")
    channels=allowed_channels(None,"direct" if mode=="direct" else "proxy")
    if not channels and mode=="auto":channels=allowed_channels(None,"direct")
    errors=[]
    for route in channels:
        try:
            with requests.Session() as session:
                session.trust_env=False
                proxies={"http":route.proxy_url,"https":route.proxy_url} if route.proxy_url else {}
                for supplied,expected in [(None,{200,204}),("invalid-code",{403}),(code,{200})]:
                    headers={"Cache-Control":"no-cache"}
                    if supplied:headers["X-WinBox-Test-Code"]=supplied
                    with session.get(config["manifest_url"],params={"access-check":os.urandom(8).hex()},headers=headers,
                                     proxies=proxies,timeout=(5,20),allow_redirects=False,stream=True) as response:
                        if response.status_code not in expected:raise ValueError("Test-code gateway check failed: HTTP "+str(response.status_code))
                        if response.status_code==200:
                            data=bytearray()
                            for block in response.iter_content(8192):
                                data.extend(block)
                                if len(data)>65536:raise ValueError("Manifest exceeds size limit")
                            release=verify_manifest(data,PUBLIC_KEY)
                            if supplied is None and "_" in release.version:raise ValueError("Public channel exposed a test release")
            save_code(code,publisher=True)
            print("Live no-code, invalid-code and authorized signed-manifest checks passed",flush=True)
            return 0
        except requests.RequestException as exc:errors.append(type(exc).__name__)
    raise RuntimeError("No usable route for test-code verification: "+", ".join(errors))

if __name__=="__main__":
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
