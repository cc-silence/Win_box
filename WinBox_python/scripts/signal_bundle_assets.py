"""Verify bundled signal objects and source-to-release catalog identity."""
import json
from pathlib import Path
from modules.capture_services.openwrt.bundled_signal_packages import SignalBundleRepository


def verify_signal_bundle_coverage(profiles):
    """按独立支持矩阵检查版本和架构覆盖，避免漏项仍通过资源校验。"""
    matrix = json.loads(Path(__file__).with_name('signal_bundle_profiles.json').read_text(encoding='utf-8'))
    if matrix.get('schema_version') != 1:
        raise ValueError('Invalid signal support matrix')
    required = {(release, arch) for release in matrix['releases'] for arch in matrix['architectures']}
    required.update(tuple(profile) for profile in matrix['additional_profiles'])
    available = {(profile['version'], profile['architecture']) for profile in profiles}
    missing = required - available
    if missing:
        raise ValueError('Missing required signal profiles: ' + ', '.join('/'.join(profile) for profile in sorted(missing)))


def verify_signal_bundle_assets(package_root, source_root):
    """核对发布目录与源码清单一致，并校验全部离线包。"""
    relative=Path('bin')/'openwrt_signal'
    destination=Path(package_root)/relative
    source=Path(source_root)/relative
    if (destination/'catalog.json').read_bytes() != (source/'catalog.json').read_bytes():
        raise ValueError('Signal bundle catalog differs from source')
    repository = SignalBundleRepository(destination)
    verify_signal_bundle_coverage(repository._catalog())
    return repository.verify_all()
