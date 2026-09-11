"""抓包功能独立配置管理器。"""

import copy
import json
from pathlib import Path

from modules.config_manager import APP_DIR_TOKEN, CONFIG_DIR, USER_DOWNLOADS_TOKEN, make_portable_path, resolve_portable_path
from modules.config_services.verified_result_paths import bounded_paths


CAPTURE_SETTINGS_FILE = CONFIG_DIR / "capture_settings.json"
CAPTURE_OUTPUT_DIR_NAME = "winbox抓包"


class CaptureSettingsManager:
    """读取、标准化并保存抓包设置。

    参数：path 默认指向 config/capture_settings.json，测试可传临时文件。
    返回值：load 返回完整字典；save 写入标准化字典。
    副作用：save 使用临时文件原子替换目标配置；SSH 密码明确不进入配置文件。
    """

    DEFAULTS = {
        "version": 2,
        "last_tab": "openwrt",
        "crack": {
            "last_tab": "work",
            "hashcat_path": f"{APP_DIR_TOKEN}\\bin\\hashcat\\hashcat.exe",
            "compute_mode": "gpu",
            "gpu_device": "",
            "mask_ssid_column": False,
            "mask_bssid_column": False,
            "workload": 3,
            "cpu_threads": 0,
            "dictionaries": [],
            "mask": "",
            "after_action": "none",
            "import_dir": "",
            "dictionary_dir": "",
            "settings_splitter_sizes": [825, 375],
            "targets": [],
            "info_splitter_sizes": [500, 110],
            "output_dir": f"{USER_DOWNLOADS_TOKEN}\\winbox跑包",
            "auto_open_dir": True,
        },
        "openwrt": {
            "last_tab": "capture",
            "host": "192.168.1.1",
            "port": 22,
            "user": "root",
            "remember_password": False,
            "auth_method": "password",
            "private_key_path": "",
            "trusted_host_fingerprints": {},
            "remember_host_fingerprint": False,
            "mode": "filter",
            "band": "2.4G",
            "scan_seconds": 24,
            "skip_scan_confirmation": False,
            "access_point_column_widths": [],
            "refresh_seconds": 10,
            "idle_timeout_seconds": 180,
            "pmkid_idle_timeout_seconds": 180,
            "handshake_rounds": 3,
            "handshake_rounds_infinite": False,
            "remote_work_root": "/tmp/winbox-capture",
            "output_dir": f"{USER_DOWNLOADS_TOKEN}\\winbox抓包",
            "auto_open_dir": True,
            "keep_raw_capture": True,
            "generate_22000": True,
            "pmkid_active_beacon": False,
            "idle_radio_only": False,
            "active_deauth": True,
            "online_dependency_install": True,
            "memory_warning_mb": 32,
            "memory_stop_mb": 5,
            "enabled_features": {
                "scan": True,
                "handshake": True,
                "pmkid": True,
                "wps": True,
                "password": True,
            },
            "verified_bssids": {},
            "wps_defaults": {
                "pin_speed": 1.0,
                "pin_timeout": 5.0,
                "attack_seconds": 60,
                "attack_rounds": 1,
                "additional_args": "-S -N -l 30",
                "spoof_mac_enabled": False,
                "spoof_mac": "",
                "pin_order": "0123456789",
                "random_order": False,
                "partial_pin": "",
                "resume_file": "",
                "mode": "normal",
            },
            "password_dictionary": f"{APP_DIR_TOKEN}\\bin\\crack_password.txt",
        },
    }

    def __init__(self, path=CAPTURE_SETTINGS_FILE):
        self.path = Path(path)

    def load(self):
        """读取配置并补齐默认字段；损坏、类型错误或缺失时安全回退默认值。"""

        data = copy.deepcopy(self.DEFAULTS)
        if self.path.is_file():
            try:
                source = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                source = {}
            if isinstance(source, dict):
                data.update({key: value for key, value in source.items() if key not in {"crack", "openwrt"}})
                for section in ("crack", "openwrt"):
                    value = source.get(section)
                    if isinstance(value, dict):
                        data[section].update(value)
        return self.normalize(data)

    def save(self, data):
        """标准化并原子保存配置，返回最终写入的数据。"""

        payload = self.normalize(data)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp_path.replace(self.path)
        return payload

    def normalize(self, data):
        """把外部或损坏配置限制到执行器可接受的范围，不修改传入对象。"""

        source = data if isinstance(data, dict) else {}
        result = copy.deepcopy(self.DEFAULTS)
        result["version"] = self.DEFAULTS["version"]
        result["last_tab"] = "crack" if source.get("last_tab") == "crack" else "openwrt"
        for section in ("crack", "openwrt"):
            value = source.get(section)
            if isinstance(value, dict):
                # 只接收已声明字段，避免旧配置或手工注入的 password、私钥等敏感字段
                # 被原样回写到可复制的 JSON 文件。
                result[section].update(
                    {key: value[key] for key in result[section] if key in value}
                )
        crack = result["crack"]
        crack["last_tab"] = "settings" if crack.get("last_tab") == "settings" else "work"
        crack["hashcat_path"] = self._portable_optional_path(crack.get("hashcat_path"))
        crack["compute_mode"] = crack.get("compute_mode") if crack.get("compute_mode") in {"cpu", "gpu"} else "gpu"
        crack["gpu_device"] = str(crack.get("gpu_device", "") or "").strip()[:64]
        for key in ("mask_ssid_column", "mask_bssid_column"):
            crack[key] = self._bool(crack.get(key), False)
        crack["workload"] = self._clamp_int(crack.get("workload"), 1, 4, 3)
        crack["cpu_threads"] = self._clamp_int(crack.get("cpu_threads"), 0, 64, 0)
        crack["dictionaries"] = self._crack_dictionaries(crack.get("dictionaries"))
        crack["mask"] = str(crack.get("mask", "") or "").strip()[:256]
        crack["after_action"] = crack.get("after_action") if crack.get("after_action") in {
            "sleep", "hibernate", "shutdown"} else "none"
        crack["import_dir"] = self._portable_optional_path(crack.get("import_dir"))
        crack["dictionary_dir"] = self._portable_optional_path(crack.get("dictionary_dir"))
        settings_sizes = crack.get("settings_splitter_sizes")
        if not isinstance(settings_sizes, list) or len(settings_sizes) != 2:
            settings_sizes = [825, 375]
        crack["settings_splitter_sizes"] = [self._clamp_int(value, 40, 10000, default)
            for value, default in zip(settings_sizes, [825, 375])]
        crack["targets"] = self._crack_targets(crack.get("targets"))
        sizes = crack.get("info_splitter_sizes")
        if not isinstance(sizes, list) or len(sizes) != 2:
            sizes = [500, 110]
        crack["info_splitter_sizes"] = [
            self._clamp_int(sizes[0], 40, 2000, 500),
            self._clamp_int(sizes[1], 40, 2000, 110),
        ]
        crack["output_dir"] = self._portable_output_path(crack.get("output_dir"))
        crack["auto_open_dir"] = self._bool(crack.get("auto_open_dir"), True)
        openwrt = result["openwrt"]
        # 三个内部页面仅保存导航位置，不保存路由器无线配置或密码。
        openwrt["last_tab"] = openwrt.get("last_tab") if openwrt.get("last_tab") in {"settings", "signals"} else "capture"
        openwrt["host"] = str(openwrt.get("host", "")).strip()
        openwrt["port"] = self._clamp_int(openwrt.get("port"), 1, 65535, 22)
        openwrt["user"] = str(openwrt.get("user", "root")).strip() or "root"
        openwrt["remember_password"] = self._bool(openwrt.get("remember_password"), False)
        openwrt["auth_method"] = "private_key" if openwrt.get("auth_method") == "private_key" else "password"
        openwrt["private_key_path"] = self._portable_optional_path(openwrt.get("private_key_path"))
        openwrt["remember_host_fingerprint"] = self._bool(
            openwrt.get("remember_host_fingerprint"),
            False,
        )
        fingerprints = openwrt.get("trusted_host_fingerprints")
        openwrt["trusted_host_fingerprints"] = {
            str(key): str(value)
            for key, value in (fingerprints.items() if isinstance(fingerprints, dict) else ())
            if str(key).strip() and str(value).strip()
        }
        openwrt["mode"] = "global" if openwrt.get("mode") == "global" else "filter"
        openwrt["band"] = "5G" if openwrt.get("band") == "5G" else "2.4G"
        openwrt["scan_seconds"] = self._clamp_int(openwrt.get("scan_seconds"), 5, 120, 24)
        openwrt["skip_scan_confirmation"] = self._bool(
            openwrt.get("skip_scan_confirmation"),
            False,
        )
        widths = openwrt.get("access_point_column_widths")
        openwrt["access_point_column_widths"] = [
            self._clamp_int(width, 40, 600, 80)
            for width in (widths if isinstance(widths, list) else [])[:8]
        ]
        openwrt["refresh_seconds"] = self._clamp_int(openwrt.get("refresh_seconds"), 1, 60, 10)
        openwrt["idle_timeout_seconds"] = self._clamp_int(openwrt.get("idle_timeout_seconds"), 0, 3600, 180)
        openwrt["pmkid_idle_timeout_seconds"] = self._clamp_int(openwrt.get("pmkid_idle_timeout_seconds"), 0, 3600, 180)
        openwrt["handshake_rounds"] = self._clamp_int(openwrt.get("handshake_rounds"), 1, 99, 3)
        openwrt["handshake_rounds_infinite"] = self._bool(openwrt.get("handshake_rounds_infinite"), False)
        remote_root = str(openwrt.get("remote_work_root", "/tmp/winbox-capture")).strip()
        openwrt["remote_work_root"] = remote_root if remote_root.startswith("/") else "/tmp/winbox-capture"
        openwrt["output_dir"] = self._portable_output_path(openwrt.get("output_dir"))
        openwrt["auto_open_dir"] = self._bool(openwrt.get("auto_open_dir"), True)
        openwrt["keep_raw_capture"] = self._bool(openwrt.get("keep_raw_capture"), True)
        openwrt["generate_22000"] = self._bool(openwrt.get("generate_22000"), True)
        openwrt["pmkid_active_beacon"] = self._bool(openwrt.get("pmkid_active_beacon"), False)
        openwrt["idle_radio_only"] = self._bool(openwrt.get("idle_radio_only"), False)
        openwrt["active_deauth"] = self._bool(openwrt.get("active_deauth"), True)
        openwrt["online_dependency_install"] = self._bool(openwrt.get("online_dependency_install"), True)
        openwrt["memory_warning_mb"] = self._clamp_int(openwrt.get("memory_warning_mb"), 8, 4096, 32)
        openwrt["memory_stop_mb"] = self._clamp_int(openwrt.get("memory_stop_mb"), 1, 1024, 5)
        if openwrt["memory_stop_mb"] >= openwrt["memory_warning_mb"]:
            openwrt["memory_stop_mb"] = max(1, openwrt["memory_warning_mb"] - 1)
        feature_defaults = self.DEFAULTS["openwrt"]["enabled_features"]
        feature_source = openwrt.get("enabled_features")
        openwrt["enabled_features"] = {
            key: self._bool(
                feature_source.get(key) if isinstance(feature_source, dict) else None,
                default,
            )
            for key, default in feature_defaults.items()
        }
        wps_defaults = self.DEFAULTS["openwrt"]["wps_defaults"]
        wps_source = openwrt.get("wps_defaults")
        wps = copy.deepcopy(wps_defaults)
        if isinstance(wps_source, dict):
            wps.update({key: wps_source[key] for key in wps if key in wps_source})
        wps["pin_speed"] = self._clamp_float(wps.get("pin_speed"), 0.0, 100.0, 1.0)
        wps["pin_timeout"] = self._clamp_float(wps.get("pin_timeout"), 0.0, 100.0, 5.0)
        wps["attack_seconds"] = self._clamp_int(wps.get("attack_seconds"), 0, 3600, 60)
        wps["attack_rounds"] = self._clamp_int(wps.get("attack_rounds"), 1, 20, 1)
        wps["additional_args"] = str(wps.get("additional_args", "")).strip()
        wps["spoof_mac_enabled"] = self._bool(wps.get("spoof_mac_enabled"), False)
        wps["spoof_mac"] = str(wps.get("spoof_mac", "")).strip()
        pin_order = "".join(char for char in str(wps.get("pin_order", "")) if char.isdigit())
        wps["pin_order"] = pin_order or "0123456789"
        wps["random_order"] = self._bool(wps.get("random_order"), False)
        wps["partial_pin"] = "".join(char for char in str(wps.get("partial_pin", "")) if char.isdigit())[:8]
        wps["resume_file"] = self._portable_optional_path(wps.get("resume_file"))
        wps["mode"] = wps.get("mode") if wps.get("mode") in {"normal", "quick", "offline"} else "normal"
        openwrt["wps_defaults"] = wps
        openwrt["password_dictionary"] = self._portable_optional_path(openwrt.get("password_dictionary"))
        openwrt["verified_bssids"] = self._verified_history(openwrt.get("verified_bssids"))
        return result

    @classmethod
    def _verified_history(cls, value):
        """清洗已抓出可用包的 BSSID 名单，只保留可显示的非敏感字段。

        参数 value 是外部传入的原始字典。返回值是 {大写BSSID: {ssid, first_seen,
        cap_path, hc22000_path, hccapx_path}}，键非法、字段多余的一律丢弃；超过
        200 条时按 first_seen 只留最新的，防止配置文件无限膨胀。
        """

        import re

        cleaned = []
        if isinstance(value, dict):
            for key, entry in value.items():
                bssid = str(key or "").strip().upper()
                if not re.fullmatch(r"[0-9A-F]{2}(?::[0-9A-F]{2}){5}", bssid):
                    continue
                if not isinstance(entry, dict):
                    continue
                cleaned.append(
                    (
                        str(entry.get("first_seen", "")),
                        bssid,
                        {
                            "ssid": str(entry.get("ssid", ""))[:64],
                            "first_seen": str(entry.get("first_seen", ""))[:32],
                            "cap_path": str(entry.get("cap_path", ""))[:512],
                            "hc22000_path": str(entry.get("hc22000_path", ""))[:512],
                            "hccapx_path": str(entry.get("hccapx_path", ""))[:512],
                            **({"artifact_paths": bounded_paths(entry["artifact_paths"])}
                               if isinstance(entry.get("artifact_paths"), (list, tuple)) else {}),
                        },
                    )
                )
        cleaned.sort(key=lambda item: item[0])
        return {bssid: record for _, bssid, record in cleaned[-200:]}

    @classmethod
    def _crack_targets(cls, value):
        """清洗跑包目标列表；只留文件引用与状态，不含密码，最多 100 条。"""

        cleaned = []
        if isinstance(value, list):
            for entry in value:
                if not isinstance(entry, dict):
                    continue
                hash_file = str(entry.get("hash_file", "") or "")
                if not hash_file:
                    continue
                status = str(entry.get("status", "pending") or "pending")
                cleaned.append({
                    "hash_file": hash_file[:512],
                    "source": str(entry.get("source", "") or "")[:512],
                    "mode": str(entry.get("mode", "22000") or "22000")[:16],
                    "ssid": str(entry.get("ssid", "") or "")[:64],
                    "bssid": str(entry.get("bssid", "") or "")[:32],
                    "status": status if status in {"pending", "failed", "exhausted", "cracked"} else "pending",
                    "note": str(entry.get("note", "") or "")[:256],
                    "result_file": str(entry.get("result_file", "") or "")[:512],
                    "selected": cls._bool(entry.get("selected"), False),
                    "attempt": cls._clamp_int(entry.get("attempt", 0), 0, 2147483647, 0),
                })
        return cleaned[:100]

    @classmethod
    def _crack_dictionaries(cls, value):
        """清洗跑包字典列表，只保留路径与启用开关，顺序即跑包顺序。

        参数 value 是外部传入的原始列表。返回值是 [{path, enabled}]，路径为空、
        类型非法的条目丢弃；最多保留 32 个，防止配置无限膨胀。
        """

        cleaned = []
        seen = set()
        if isinstance(value, list):
            for entry in value:
                if not isinstance(entry, dict):
                    continue
                path = cls._portable_optional_path(entry.get("path"))
                if not path or path in seen:
                    continue
                seen.add(path)
                cleaned.append({"path": path, "enabled": cls._bool(entry.get("enabled"), True)})
        return cleaned[:32]

    @staticmethod
    def resolve_path(value):
        """把输出目录中的便携令牌解析为当前电脑真实路径，不创建目录。"""

        return resolve_portable_path(value)

    @classmethod
    def default_output_dir(cls):
        """返回当前电脑上的默认抓包结果目录，不创建文件夹。"""

        return resolve_portable_path(
            f"{USER_DOWNLOADS_TOKEN}\\{CAPTURE_OUTPUT_DIR_NAME}"
        )

    @classmethod
    def normalized_output_dir(cls, value):
        """返回自动带有 `winbox抓包` 子目录的绝对路径。

        参数：value 可以是用户选择的基础目录、最终目录或便携路径。
        返回值：绝对 Path；路径末级已经是 `winbox抓包` 时不重复追加。
        副作用：无，不创建目录。
        """

        text = str(value or "").strip()
        if not text or text == USER_DOWNLOADS_TOKEN:
            return cls.default_output_dir()
        resolved = resolve_portable_path(text)
        if resolved.name.casefold() == CAPTURE_OUTPUT_DIR_NAME.casefold():
            return resolved
        return resolved / CAPTURE_OUTPUT_DIR_NAME

    @classmethod
    def portable_output_dir(cls, value):
        """规范化结果目录后转成可移植配置路径。"""

        return make_portable_path(cls.normalized_output_dir(value))

    @classmethod
    def _portable_output_path(cls, value):
        return cls.portable_output_dir(value)

    @staticmethod
    def _portable_optional_path(value):
        text = str(value or "").strip()
        if not text or text.startswith("{"):
            return text
        return make_portable_path(text)

    @staticmethod
    def _clamp_int(value, minimum, maximum, default):
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = default
        return max(minimum, min(number, maximum))

    @staticmethod
    def _clamp_float(value, minimum, maximum, default):
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = default
        return max(minimum, min(number, maximum))

    @staticmethod
    def _bool(value, default=False):
        if isinstance(value, bool):
            return value
        if value is None:
            return default
        return str(value).strip().lower() in {"1", "true", "yes", "on"}
