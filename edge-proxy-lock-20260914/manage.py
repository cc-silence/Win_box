"""Install/undo a persistent Edge-only non-loopback firewall block."""
import ctypes
import datetime
import json
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / 'WinBox_python'))
from modules.platform_services.local_gpo_firewall import LocalGroupPolicy, _policy_mutex, _powershell_json

EDGE = Path(r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe')
RULE_ID = '{D7936C30-92BA-499D-A1ED-ED9EA78325B0}'
ADDRESSES = ['0.0.0.0-126.255.255.255', '128.0.0.0-255.255.255.255', '::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff']
VALUE = ('v2.30|Action=Block|Active=TRUE|Dir=Out|'
         f'RA4={ADDRESSES[0]}|RA4={ADDRESSES[1]}|RA6={ADDRESSES[2]}|'
         f'App={EDGE}|Name=Edge Proxy Only - Block non-loopback IPv4 and IPv6|'
         'Desc=Edge proxy-only restriction; owner=cc-edge-proxy-only-v1|')

def write_json(name, data):
    (ROOT / name).write_text(json.dumps(data, ensure_ascii=True, indent=2), encoding='utf-8')

def log(message):
    with (ROOT / 'operation.log').open('a', encoding='utf-8') as stream:
        stream.write(datetime.datetime.now().isoformat(timespec='seconds') + ' ' + message + '\n')

def refresh():
    log('gpupdate started; deadline 120 seconds')
    result = subprocess.run(['gpupdate.exe', '/target:computer', '/force', '/wait:90'],
                            capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('gpupdate failed: ' + str(result.returncode))

def inspect():
    return _powershell_json(r'''
$ErrorActionPreference = 'Stop'
$rules = @(Get-NetFirewallRule -PolicyStore ActiveStore -ErrorAction Stop | Where-Object DisplayName -eq 'Edge Proxy Only - Block non-loopback IPv4 and IPv6' | ForEach-Object {
    $r = $_
    $a = $r | Get-NetFirewallApplicationFilter
    $ip = $r | Get-NetFirewallAddressFilter
    $port = $r | Get-NetFirewallPortFilter
    [pscustomobject]@{Name=$r.Name; Action=[string]$r.Action; Enabled=[string]$r.Enabled; Direction=[string]$r.Direction; Profile=[string]$r.Profile; Program=$a.Program; RemoteAddress=@($ip.RemoteAddress); Protocol=[string]$port.Protocol; Source=$r.PolicyStoreSource; Status=[string]$r.PrimaryStatus}
})
$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore | Select-Object Name,Enabled,DefaultOutboundAction)
$json = @{Rules=$rules; Profiles=$profiles} | ConvertTo-Json -Depth 6 -Compress
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
''', timeout=40)

def main(mode):
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError('Administrator required')
    if mode == 'inspect':
        return inspect()
    if not EDGE.is_file():
        raise FileNotFoundError(EDGE)
    backup_path = ROOT / 'backup.json'
    with _policy_mutex(timeout_ms=15000):
        with LocalGroupPolicy(writable=True) as policy:
            before = dict(policy.values())
            if RULE_ID in before and before[RULE_ID] != VALUE:
                raise RuntimeError('Rule ID collision or subsequent user edit; refusing overwrite')
            if mode == 'apply':
                if not backup_path.exists():
                    write_json('backup.json', {'created': datetime.datetime.now().isoformat(),
                        'program': str(EDGE), 'rule_id': RULE_ID, 'previous_rule': before.get(RULE_ID),
                        'edge_rules_before': {k: v for k, v in before.items() if str(EDGE).lower() in v.lower()}})
                log('Backup saved; saving task-owned LocalGPO rule')
                policy.replace([], [(RULE_ID, VALUE)])
            elif mode == 'undo':
                old = json.loads(backup_path.read_text(encoding='utf-8'))['previous_rule']
                policy.replace([RULE_ID], [(RULE_ID, old)] if old is not None else [])
                log('Restoring only the task-owned rule')
            else:
                raise ValueError(mode)
            policy.save()
        refresh()
        with LocalGroupPolicy() as policy:
            source = dict(policy.values())
        if mode == 'apply' and source.get(RULE_ID) != VALUE:
            raise RuntimeError('Source verification failed')
        active = inspect()
        write_json('active-' + mode + '.json', active)
        if mode == 'apply':
            rules = active['Rules']
            if len(rules) != 1:
                raise RuntimeError('Expected one active task-owned rule')
            r = rules[0]
            if not (r['Action'] == 'Block' and r['Enabled'] == 'True' and r['Direction'] == 'Outbound'
                    and r['Profile'] == 'Any' and r['Program'].lower() == str(EDGE).lower()
                    and r['Protocol'] == 'Any' and set(r['RemoteAddress']) == set(ADDRESSES)):
                raise RuntimeError('Active rule does not match requested fields')
            if not all(p['Enabled'] == 1 or p['Enabled'] is True for p in active['Profiles']):
                raise RuntimeError('Firewall not enabled in every profile')
        elif json.loads(backup_path.read_text(encoding='utf-8'))['previous_rule'] is None and active['Rules']:
            raise RuntimeError('Rule still active after undo')
    log(mode + ' verified successfully')
    return active

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'apply'
    try:
        details = main(mode)
        write_json('result-' + mode + '.json', {'success': True, 'mode': mode, 'details': details})
    except Exception:
        error = traceback.format_exc()
        log(error)
        write_json('result-' + mode + '.json', {'success': False, 'mode': mode, 'error': error})
        sys.exit(1)
