"""\u72ec\u7acb\u5b89\u88c5\u4efb\u52a1\uff1a\u9a8c\u7b7e\u3001\u4e8b\u52a1\u66ff\u6362\u4e0e\u91cd\u542f\uff0c\u901a\u8fc7\u56de\u8c03\u62a5\u544a\u771f\u5b9e\u9636\u6bb5\u3002"""
import json
import os
import subprocess
from pathlib import Path
from .catalog import parse_catalog
from .manifest import verify_manifest
from .trust import PUBLIC_KEY
from .diagnostics import record,begin_operation,exception_chain,persist_operation
from .transaction import apply,rollback,atomic_json


def run_install(job_path,notify=lambda *_:None):
    """\u6267\u884c\u5df2\u6682\u5b58\u7684\u4efb\u52a1\uff1b\u8fd4\u56de\u7ed3\u679c\uff0c\u5b89\u5168\u6062\u590d\u540e\u624d\u91cd\u542f\uff0c\u4e0d\u521b\u5efa\u754c\u9762\u3002"""
    from modules.platform_services.app_update_install import wait_for_parent
    import msvcrt
    job_path=Path(job_path).resolve();stage=job_path.parent;root=stage.parent.parent
    if stage.parent.name!='.winbox-update' or job_path.name!='job.json' or not (root/'WinBox.exe').is_file():
        raise ValueError('Invalid update job location')
    if stage.is_symlink() or stage.parent.is_symlink():raise ValueError('Linked staging directory')
    begin_operation('install')
    last_phase=[None]
    def report(phase,completed=0,total=0):
        if last_phase[0]!=phase:
            record('install_phase',stage=phase,received=completed,expected=total);last_phase[0]=phase
        value={'phase':phase,'completed':completed,'total':total}
        atomic_json(stage/'progress.json',value);notify(value)
    lock=(stage.parent/'install.lock').open('a+b')
    lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        lock.close();return {'status':'failed','error':'Another update is running','safe_to_restart':False}
    result={};can_restart=False;parent_exited=False;job={};catalog=None
    try:
        job=json.loads(job_path.read_text(encoding='utf-8'))
        desktop=job.get('desktop_archive')
        if desktop is not None and (not isinstance(desktop,str) or not Path(desktop).is_absolute() or job.get('recover')):
            raise ValueError('Invalid desktop archive request')
        report('waiting')
        wait_for_parent(int(job['parent_pid']),root/'WinBox.exe')
        parent_exited=True
        if job.get('recover'):
            report('rollback');rollback(root,stage,report)
        else:
            report('checking')
            release=verify_manifest((stage/'manifest.json').read_bytes(),PUBLIC_KEY)
            record('install_release_verified',version=release.version,revision=release.catalog_sha256)
            if release.catalog_sha256!=stage.name:raise ValueError('Staging identity differs from signature')
            catalog=parse_catalog((stage/'catalog.json').read_bytes(),release)
            def validate():
                report('validating')
                environment=os.environ.copy();environment['PYINSTALLER_RESET_ENVIRONMENT']='1'
                check=subprocess.run([str(root/'WinBox.exe'),'--smoke-test'],cwd=root,env=environment,
                    timeout=90,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                if check.returncode:raise ValueError('New application startup validation failed: '+str(check.returncode))
            apply(root,stage,catalog,validate,stage_progress=report)
        result={'status':'recovered' if job.get('recover') else 'applied'}
        can_restart=True
    except Exception as exc:
        record('install_failed',error_type=type(exc).__name__,chain=exception_chain(exc))
        can_restart=parent_exited and not (root/'.winbox-update/active.json').exists()
        result={'status':'failed','error':str(exc)}
    finally:
        # Keep the installation lock until the verified archive and result have been written.
        try:
            if result.get('status') == 'applied' and job.get('desktop_archive'):
                from .archive import create_desktop_archive
                try:
                    path=create_desktop_archive(root,catalog,job['desktop_archive'],report)
                    result['archive_path']=str(path)
                except Exception as exc:
                    # The application transaction already succeeded; an export failure must not undo it.
                    result['archive_error']=str(exc)
            if result.get('status') in {'applied','recovered'}:
                from .cache import cleanup_stage
                try:result['cleanup_pending']=not cleanup_stage(stage)
                except (OSError,ValueError) as exc:
                    result['cleanup_pending']=True;result['cleanup_error']=str(exc)
            result['safe_to_restart']=can_restart
            atomic_json(stage/'result.json',result)
        finally:
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1);lock.close()
    if can_restart:
        try:
            report('restarting')
            env=os.environ.copy();env['PYINSTALLER_RESET_ENVIRONMENT']='1'
            args=[str(root/'WinBox.exe')]
            if job.get('desktop_archive'):args.extend(['--update-result',stage.name])
            subprocess.Popen(args,cwd=root,env=env,creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            result['status']='failed';result['error']='Unable to reopen WinBox: '+str(exc)
            atomic_json(stage/'result.json',result)
    record('installer_completed',result=result.get('status',''),safe_to_restart=can_restart,cleanup_pending=result.get('cleanup_pending',False))
    persist_operation(root)
    return result
