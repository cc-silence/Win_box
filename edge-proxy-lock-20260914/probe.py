"""Isolated Edge smoke checks; never touch the user's browser profile."""
import datetime
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
results = json.loads((ROOT / 'probe-results.json').read_text(encoding='utf-8'))
for label, extra in [('lan-direct', [])]:
    profile = Path(tempfile.mkdtemp(prefix='edge-probe-', dir=ROOT)).resolve()
    netlog = ROOT / (label + '-netlog.json')
    args = [EDGE, '--headless=new', '--disable-gpu', '--no-first-run',
            '--no-default-browser-check', '--disable-extensions',
            '--user-data-dir=' + str(profile), '--log-net-log=' + str(netlog),
            '--dump-dom', '--timeout=15000'] + extra + ['http://192.168.11.1/']
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    (ROOT / 'probe-state.json').write_text(json.dumps({'label': label, 'pid': p.pid,
        'started': datetime.datetime.now().isoformat(), 'deadline_seconds': 30}), encoding='utf-8')
    try:
        out, err = p.communicate(timeout=30)
        text = out.decode('utf-8', errors='replace')
        title = re.search(r'<title>(.*?)</title>', text, re.S)
        row = {'case': label, 'exit_code': p.returncode,
               'title': title.group(1) if title else None,
               'example_domain_loaded': '<title>Example Domain</title>' in text,
               'network_denied': 'ERR_NETWORK_ACCESS_DENIED' in text,
               'errors': sorted(set(re.findall(r'ERR_[A-Z_]+', text)))}
    except subprocess.TimeoutExpired:
        subprocess.run(['taskkill.exe', '/PID', str(p.pid), '/T', '/F'],
                       capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        p.communicate(timeout=5)
        row = {'case': label, 'timeout': True}
    if netlog.exists():
        try:
            data = json.loads(netlog.read_text(encoding='utf-8'))
            types = {v: k for k, v in data['constants']['logEventTypes'].items()}
            row['proxy_config'] = [e.get('params') for e in data['events']
                                   if types.get(e['type']) == 'PROXY_CONFIG_CHANGED']
            row['tcp_connect'] = [e.get('params') for e in data['events']
                                  if types.get(e['type']) == 'TCP_CONNECT'][-15:]
        except (ValueError, KeyError) as e:
            row['netlog_error'] = str(e)
    results.append(row)
    (ROOT / 'probe-results.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    # Remove only the freshly created, validated isolated test profile.
    if profile.parent == ROOT and profile.name.startswith('edge-probe-'):
        try:
            shutil.rmtree(profile)
        except OSError as e:
            row['profile_cleanup_error'] = str(e)
(ROOT / 'probe-results.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
(ROOT / 'probe-done.json').write_text(json.dumps({'completed': True}), encoding='utf-8')
