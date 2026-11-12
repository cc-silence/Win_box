"""按 alpha 一版、正式版一版清理 R2 旧版，与发布共用锁和存储策略。"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))


def main(argv=None):
    """默认备份并清理；--dry-run 只生成计划，不删除云端文件。"""
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    from modules.app_update_services.trust import PUBLIC_KEY
    from scripts.publish_app_update import run_tool
    import msvcrt
    logs = ROOT / 'build/app-update-logs'; logs.mkdir(parents=True, exist_ok=True)
    lock = (logs / 'publisher.lock').open('a+b'); lock.seek(0)
    try: msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close(); raise RuntimeError('A publication or cleanup is already running')
    try:
        report = json.loads(run_tool(['node', 'r2_publish.mjs', 'cleanup-plan' if args.dry_run else 'cleanup', PUBLIC_KEY], timeout=1200))
        output = logs / ('storage-cleanup-' + datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S') + '.json')
        output.write_text(json.dumps(report, indent=2), encoding='utf-8')
        summary = {key: report.get(key) for key in ('status', 'beforeBytes', 'afterBytes', 'reclaimedBytes', 'removedVersions', 'protectedVersions', 'backup')}
        summary['objects'] = len(report.get('objects', [])); summary['report'] = str(output)
        print(json.dumps(summary, indent=2)); return 0
    finally:
        lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1); lock.close()


if __name__ == '__main__': raise SystemExit(main())
