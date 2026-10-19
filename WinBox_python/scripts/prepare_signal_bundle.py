"""Prepare only approved signal dependencies; verify each official object."""
import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Event
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from modules.capture_services.openwrt.signal_package_feed import fetch_bytes, download_session
from modules.capture_services.openwrt.signal_commands import SIGNAL_PACKAGES
from modules.capture_services.openwrt.bundled_signal_packages import SignalBundleRepository
from scripts.signal_bundle_assets import verify_signal_bundle_coverage


def prepare(inventory, destination, limit=None):
    """从已审核索引下载信号依赖，逐文件校验后原子发布清单。"""
    data=json.loads(Path(inventory).read_text(encoding='utf-8'))
    profiles=[];objects={}
    for source in data['profiles']:
        if source['status']!='index_verified' or source['signal']['roots_missing']:
            raise ValueError('Incomplete approved signal index')
        rows=[]
        for item in source['signal']['packages']:
            row=dict(item)
            row['url']=item['base_url']+'/'+item['filename']
            sha=item['sha256']
            shared=objects.setdefault(sha,row)
            if shared['size']!=row['size']:raise ValueError('Inconsistent shared bytes')
            row['blob']='objects/'+sha+'/'+shared['filename']
            rows.append(row)
        profiles.append(dict(version=source['release'],architecture=source['arch'],
                             package_manager='opkg',roots=list(SIGNAL_PACKAGES),packages=rows))
    catalog=dict(schema_version=1,purpose='signal-management',profiles=profiles)
    verify_signal_bundle_coverage(profiles)
    destination=Path(destination)
    destination.mkdir(parents=True,exist_ok=True)
    draft=destination/'catalog.pending.json'
    draft.write_text(json.dumps(catalog,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    # Validate every record before making the first network request.
    repository=SignalBundleRepository(destination)
    for profile in profiles:repository._records(profile)
    selected=list(objects.items())[:limit]
    cancel=Event()
    def fetch_object(item):
        if cancel.is_set():raise InterruptedError('Preparation cancelled')
        sha,row=item
        target=destination/'objects'/sha/row['filename']
        if target.is_file() and target.stat().st_size==row['size'] and hashlib.sha256(target.read_bytes()).hexdigest()==sha:
            return
        with download_session():
            raw=fetch_bytes(row['url'],timeout=30,limit=row['size']+1,cancel_event=cancel)
        if len(raw)!=row['size'] or hashlib.sha256(raw).hexdigest()!=sha:
            raise ValueError('Official package checksum mismatch: '+row['filename'])
        target.parent.mkdir(parents=True,exist_ok=True)
        temporary=target.with_suffix('.ipk.part')
        temporary.write_bytes(raw)
        temporary.replace(target)
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending={pool.submit(fetch_object,item):item[1]['name'] for item in selected}
        for number,future in enumerate(as_completed(pending),1):
            try:future.result()
            except Exception:
                cancel.set()
                for job in pending:job.cancel()
                raise
            if number%10==0 or number==len(selected):print(f'verified {number}/{len(selected)}',flush=True)
    if limit is None:
        for profile in profiles:
            records,paths=repository._records(profile)
            for name,package in records.items():repository._verify(paths[name],package)
        draft.replace(destination/'catalog.json')
        summary=repository.verify_all()
        print(json.dumps(summary),flush=True)
        return summary
    return dict(prefetched=len(selected),published=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--inventory',required=True)
    parser.add_argument('--destination',default=str(ROOT/'bin'/'openwrt_signal'))
    parser.add_argument('--limit',type=int)
    args=parser.parse_args()
    prepare(args.inventory,args.destination,args.limit)
