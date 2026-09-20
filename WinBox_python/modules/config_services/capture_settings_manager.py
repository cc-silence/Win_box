"""抓包功能独立配置管理器。"""

import copy
import json
from pathlib import Path

from modules.config_manager import APP_DIR_TOKEN, CONFIG_DIR, USER_DOWNLOADS_TOKEN, make_portable_path, resolve_portable_path
from modules.config_services.verified_result_paths import PATH_FIELDS, bounded_paths


CAPTURE_SETTINGS_FILE = CONFIG_DIR / "capture_settings.json"
CAPTURE_OUTPUT_DIR_NAME = "winbox抓包"
CRACK_OUTPUT_DIR_NAME = "winbox跑包"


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
            "use_cuda": False,
            "gpu_identity": "",
            "gpu_backend": "",
            "mask_ssid_column": False,
            "mask_bssid_column": False,
            "workload": 3,
            "cpu_threads": 0,
            "dictionaries": [],
            "try_ssid_password": True,
            "preset_sequential": True,
            "dictionary_presets": None,
            "selected_dictionary_presets": None,
            "editing_dictionary_preset": "default",
            "mask": "",
            "after_action": "none",
            "import_dir": "",
            "import_folder_dir": "",
            "dictionary_dir": "",
            "dictionary_table_height": 240,
            "settings_splitter_sizes": [825, 375],
            "targets": [],
            "info_splitter_sizes": [500, 110],
            "output_dir": f"{USER_DOWNLOADS_TOKEN}\\winbox跑包",
            "auto_open_dir": True,
            "handshake_conversion": {
                "input_table_height": None,
                "inputs": [], "formats": ["22000"], "splitter_sizes": [825, 375],
                "output_dir": f"{USER_DOWNLOADS_TOKEN}\\winbox转换",
            },
            "wordlist_tools": {
                "after_action": "none",
                "input_table_height": 210,
                "operation": "auto", "inputs": [],
                "target": "", "targets": [], "compare_inner_dedup": False,
                "dedup_prefer_large": True,
                "save_removed": False,
                "performance": "balanced", "splitter_sizes": [825, 375],
                "output_dir": f"{USER_DOWNLOADS_TOKEN}\\winbox字典",
                "memory_mb": 512, "split_mode": "parts",
                "split_parts": 2, "split_size_mb": 100,
                "filter_length": False, "min_length": 8, "max_length": 64,
                "filter_chinese": False,
                "resume_dir": "",
            },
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
            "auto_parallel_radios": False,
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
        result = self.normalize(data)
        self._saved_payload = copy.deepcopy(result)
        return result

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
        self._saved_payload = copy.deepcopy(payload)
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
        crack["last_tab"] = crack.get("last_tab") if crack.get("last_tab") in {"settings", "dictionary", "tools", "conversion"} else "work"
        crack["handshake_conversion"] = self.normalize_handshake_conversion(crack.get("handshake_conversion"))
        crack["wordlist_tools"] = self.normalize_wordlist_tools(crack.get("wordlist_tools"))
        crack["hashcat_path"] = self._portable_optional_path(crack.get("hashcat_path"))
        crack["compute_mode"] = crack.get("compute_mode") if crack.get("compute_mode") in {"cpu", "gpu"} else "gpu"
        crack["gpu_device"] = str(crack.get("gpu_device", "") or "").strip()[:64]
        crack.update(self.normalize_gpu_settings(crack))
        for key in ("mask_ssid_column", "mask_bssid_column"):
            crack[key] = self._bool(crack.get(key), False)
        crack["workload"] = self._clamp_int(crack.get("workload"), 1, 4, 3)
        crack["cpu_threads"] = self._clamp_int(crack.get("cpu_threads"), 0, 64, 0)
        crack["dictionaries"] = self._crack_dictionaries(crack.get("dictionaries"))
        crack["try_ssid_password"] = self._bool(crack.get("try_ssid_password"), True)
        crack["preset_sequential"] = self._bool(crack.get("preset_sequential"), True)
        crack.update(self.normalize_dictionary_presets(crack))
        crack["mask"] = str(crack.get("mask", "") or "").strip()[:256]
        crack["after_action"] = crack.get("after_action") if crack.get("after_action") in {
            "sleep", "hibernate", "shutdown"} else "none"
        crack["import_dir"] = self._portable_optional_path(crack.get("import_dir"))
        crack["import_folder_dir"] = self._portable_optional_path(crack.get("import_folder_dir"))
        crack["dictionary_dir"] = self._portable_optional_path(crack.get("dictionary_dir"))
        crack["dictionary_table_height"] = self._clamp_int(crack.get("dictionary_table_height"), 240, 2000, 240)
        settings_sizes = crack.get("settings_splitter_sizes")
        if not isinstance(settings_sizes, list) or len(settings_sizes) != 2:
            settings_sizes = [825, 375]
        crack["settings_splitter_sizes"] = [self._clamp_int(value, 40, 10000, default)
            for value, default in zip(settings_sizes, [825, 375])]
        if sum(crack["settings_splitter_sizes"]) < 300:
            crack["settings_splitter_sizes"] = [825, 375]
        crack["targets"] = self._crack_targets(crack.get("targets"))
        sizes = crack.get("info_splitter_sizes")
        if not isinstance(sizes, list) or len(sizes) != 2:
            sizes = [500, 110]
        crack["info_splitter_sizes"] = [
            self._clamp_int(sizes[0], 40, 2000, 500),
            self._clamp_int(sizes[1], 40, 2000, 110),
        ]
        if sum(crack["info_splitter_sizes"]) < 300:
            crack["info_splitter_sizes"] = [500, 110]
        crack["output_dir"] = self._portable_crack_output_path(crack.get("output_dir"))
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
        openwrt["auto_parallel_radios"] = self._bool(openwrt.get("auto_parallel_radios"), False)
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
    def normalize_gpu_settings(cls, settings):
        """标准化显式后端偏好及选卡绑定；旧编号没有后端依据，回到可见自动选择。"""
        import re
        use_cuda = cls._bool(settings.get("use_cuda"), False)
        backend = str(settings.get("gpu_backend", "") or "").lower()
        device = str(settings.get("gpu_device", "") or "").strip()
        identity = str(settings.get("gpu_identity", "") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]\|(?:nvidia|amd|intel)", identity):
            identity = ""
        if backend not in {"cuda", "opencl"} or not re.fullmatch(r"[1-9][0-9]*", device):
            device, identity, backend = "", "", ""
        return {"use_cuda": use_cuda, "gpu_device": device, "gpu_identity": identity, "gpu_backend": backend}

    def save_crack_navigation(self, tab):
        """只持久化导航位置，避免切页重收集目标、字典和解析全部文件路径。"""
        if tab not in {"work", "settings", "dictionary", "tools", "conversion"}:
            raise ValueError("无效的跑包标签位置。")
        if not hasattr(self, "_saved_payload"):
            self.load()
        payload = dict(self._saved_payload)
        payload["crack"] = dict(payload["crack"], last_tab=tab)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp_path.replace(self.path)
        self._saved_payload = payload

    @classmethod
    def normalize_handshake_conversion(cls, value):
        """转换独立偏好，不截断输入列表；任务入口明确校验数量上限。"""
        data = copy.deepcopy(cls.DEFAULTS["crack"]["handshake_conversion"])
        if isinstance(value, dict):
            data.update({key: value[key] for key in data if key in value})
        if data["input_table_height"] is not None:
            data["input_table_height"] = cls._clamp_int(data["input_table_height"], 240, 2000, 240)
        values = data["inputs"] if isinstance(data["inputs"], (list, tuple)) else []
        data["inputs"] = list(dict.fromkeys(cls.conversion_path(path, portable=True)
            for path in values if isinstance(path, str) and path.strip()))
        values = data["formats"] if isinstance(data["formats"], (list, tuple)) else []
        data["formats"] = [fmt for fmt in ("22000", "hccapx", "cap", "pcap", "pcapng") if fmt in values]
        data["output_dir"] = cls.conversion_path(data["output_dir"], portable=True)
        sizes = data["splitter_sizes"]
        if not isinstance(sizes, (list, tuple)) or len(sizes) != 2:
            sizes = [825, 375]
        data["splitter_sizes"] = [cls._clamp_int(v, 40, 10000, d) for v, d in zip(sizes, (825, 375))]
        if sum(data["splitter_sizes"]) < 300:
            data["splitter_sizes"] = [825, 375]
        return data

    @staticmethod
    def conversion_path(value, portable=False):
        """转换表单使用纯词法便携路径；无效输入原样回显，启动时明确拒绝。"""
        from pathlib import PureWindowsPath
        from .verified_result_paths import resolve_result_path, token_roots
        text = str(value or "").strip()
        resolved = resolve_result_path(text)
        if not resolved:
            return text
        if portable:
            for token, root in token_roots().items():
                try:
                    relative = PureWindowsPath(resolved).relative_to(PureWindowsPath(root))
                except ValueError:
                    continue
                return token + "\\" + str(relative)
        return resolved

    @classmethod
    def normalize_wordlist_tools(cls, value):
        """统一工具偏好；merge 为合并去重，concatenate 为纯合并，auto 按实际大小降序。"""
        data = copy.deepcopy(cls.DEFAULTS["crack"]["wordlist_tools"])
        if isinstance(value, dict):
            data.update({key: value[key] for key in data if key in value})
        data["input_table_height"] = cls._clamp_int(data["input_table_height"], 160, 2000, 210)
        for key in ("filter_length", "filter_chinese", "dedup_prefer_large", "save_removed"):
            data[key] = cls._bool(data[key], True if key == "dedup_prefer_large" else False)
        data["min_length"] = cls._clamp_int(data["min_length"], 0, 1048576, 8)
        data["max_length"] = max(data["min_length"], cls._clamp_int(data["max_length"], 0, 1048576, 64))
        data["operation"] = data["operation"] if data["operation"] in ("merge", "concatenate", "auto", "split", "compare", "filter") else "auto"
        data["performance"] = data["performance"] if data["performance"] in ("low", "balanced", "high") else "balanced"
        data["after_action"] = data["after_action"] if data["after_action"] in ("none", "sleep", "shutdown") else "none"
        data["target"] = cls.conversion_path(data["target"], portable=True)
        legacy_target = str(data.get("target", "") or "").strip()
        raw_targets = data.get("targets", [])
        raw_targets = raw_targets if isinstance(raw_targets, (list, tuple)) else []
        merged_targets = [path for path in
                          (cls.conversion_path(path, portable=True) for path in raw_targets
                           if isinstance(path, str) and path.strip())]
        if legacy_target:
            portable_legacy = cls.conversion_path(legacy_target, portable=True)
            if portable_legacy and portable_legacy not in merged_targets:
                merged_targets.append(portable_legacy)
        data["targets"] = list(dict.fromkeys(merged_targets))
        data["compare_inner_dedup"] = cls._bool(data.get("compare_inner_dedup", False), False)
        sizes = data["splitter_sizes"]
        if not isinstance(sizes, (list, tuple)) or len(sizes) != 2:
            sizes = [825, 375]
        data["splitter_sizes"] = [cls._clamp_int(value, 40, 10000, default)
                                  for value, default in zip(sizes, (825, 375))]
        if sum(data["splitter_sizes"]) < 300:
            data["splitter_sizes"] = [825, 375]
        data["split_mode"] = "size" if data["split_mode"] == "size" else "parts"
        for key, low, high, default in (("memory_mb", 128, 8192, 512),
                                       ("split_parts", 2, 10000, 2),
                                       ("split_size_mb", 1, 1048576, 100)):
            data[key] = cls._clamp_int(data[key], low, high, default)
        for key in ("inputs",):
            values = data[key] if isinstance(data[key], (list, tuple)) else []
            data[key] = list(dict.fromkeys(cls.conversion_path(path, portable=True)
                for path in values if isinstance(path, str) and path.strip()))
        data["output_dir"] = cls.conversion_path(data["output_dir"], portable=True)
        data["resume_dir"] = cls.conversion_path(data["resume_dir"], portable=True)
        return data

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
                named_paths = {field: str(entry.get(field, "")) for field in PATH_FIELDS}
                oversized = any(len(path) > 512 for path in named_paths.values())
                evidence = entry.get("artifact_paths")
                # 截断路径会指向另一个文件；保留未知证据，不能据此撤销完成。
                evidence = bounded_paths((*(evidence if isinstance(evidence, (list, tuple)) else ()),
                                          *(("",) if oversized else ())))
                cleaned.append(
                    (
                        str(entry.get("first_seen", "")),
                        bssid,
                        {
                            "ssid": str(entry.get("ssid", ""))[:64],
                            "first_seen": str(entry.get("first_seen", ""))[:32],
                            **{field: path if len(path) <= 512 else "" for field, path in named_paths.items()},
                            **({"artifact_paths": evidence}
                               if oversized or isinstance(entry.get("artifact_paths"), (list, tuple)) else {}),
                        },
                    )
                )
        cleaned.sort(key=lambda item: item[0])
        return {bssid: record for _, bssid, record in cleaned[-200:]}

    @classmethod
    def _crack_targets(cls, value):
        """清洗旧版跑包目标引用与状态，不截断用户目标。"""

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
                    "hash_file": hash_file,
                    "source": str(entry.get("source", "") or ""),
                    "mode": str(entry.get("mode", "22000") or "22000")[:16],
                    "ssid": str(entry.get("ssid", "") or "")[:64],
                    "ssid_hex": str(entry.get("ssid_hex", "") or ""),
                    "bssid": str(entry.get("bssid", "") or "")[:32],
                    "status": ("interrupted" if cls._bool(entry.get("processed"), False) else "pending")
                              if status in {"running", "paused"} else status
                              if status in {"pending", "failed", "exhausted", "cracked", "interrupted"} else "pending",
                    "note": str(entry.get("note", "") or "")[:256],
                    "result_file": str(entry.get("result_file", "") or "")[:512],
                    "selected": cls._bool(entry.get("selected"), False),
                    "attempt": cls._clamp_int(entry.get("attempt", 0), 0, 2147483647, 0),
                    "found_dictionary": str(entry.get("found_dictionary", "") or "")[:2048],
                    "processed": cls._bool(entry.get("processed"), False),
                    "target_id": str(entry.get("target_id", "") or ""),
                    "completed_preset_ids": list(dict.fromkeys(identity for identity in
                        (entry.get("completed_preset_ids") if isinstance(entry.get("completed_preset_ids"), list) else [])
                        if isinstance(identity, str) and identity)),
                })
        return cleaned

    @classmethod
    def _crack_dictionaries(cls, value):
        """清洗跑包字典列表，只保留路径与启用开关，顺序即跑包顺序。

        参数 value 是外部传入的原始列表。返回值是 [{path, enabled}]，路径为空、
        类型非法的条目丢弃；完整保留用户来源顺序。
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
                exclusions = entry.get("excluded_paths", [])
                exclusions = list(dict.fromkeys(cls._portable_optional_path(item)
                    for item in (exclusions if isinstance(exclusions, (list, tuple)) else [])
                    if isinstance(item, str) and item.strip()))
                cleaned.append({"path": path, "enabled": cls._bool(entry.get("enabled"), True),
                                "excluded_paths": exclusions})
        return cleaned

    @classmethod
    def normalize_dictionary_presets(cls, settings):
        """迁移旧列表并清洗稳定预设 ID；空运行选择必须保留。"""
        from uuid import uuid4
        presets, seen = [], set()
        raw = settings.get("dictionary_presets")
        if isinstance(raw, list):
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                identity = entry.get("id", "")
                identity = identity.strip() if isinstance(identity, str) else ""
                if not identity or identity in seen:
                    identity = uuid4().hex
                seen.add(identity)
                presets.append({"id": identity, "name": str(entry.get("name", "") or "").strip()[:128] or "未命名",
                                "dictionaries": cls._crack_dictionaries(entry.get("dictionaries"))})
        if not presets:
            presets = [{"id": "default", "name": "默认",
                        "dictionaries": cls._crack_dictionaries(settings.get("dictionaries"))}]
        ids = [preset["id"] for preset in presets]
        selected = settings.get("selected_dictionary_presets")
        selected = [identity for identity in ids if identity in selected] if isinstance(selected, list) else ids[:]
        editing = settings.get("editing_dictionary_preset")
        return {"dictionary_presets": presets, "selected_dictionary_presets": selected,
                "editing_dictionary_preset": editing if editing in ids else ids[0]}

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
    def normalized_crack_output_dir(cls, value):
        """规范跑包根目录，仅修正末级已知旧后缀，不移动历史文件。"""
        text = str(value or "").strip()
        resolved = resolve_portable_path(text or USER_DOWNLOADS_TOKEN)
        while resolved.name.casefold() in {CAPTURE_OUTPUT_DIR_NAME.casefold(), CRACK_OUTPUT_DIR_NAME.casefold()}:
            resolved = resolved.parent
        return resolved / CRACK_OUTPUT_DIR_NAME

    @classmethod
    def portable_crack_output_dir(cls, value):
        """把跑包最终根目录保存为便携路径。"""
        return make_portable_path(cls.normalized_crack_output_dir(value))

    @classmethod
    def _portable_output_path(cls, value):
        return cls.portable_output_dir(value)

    @classmethod
    def _portable_crack_output_path(cls, value):
        """配置标准化使用独立的跑包目录政策。"""
        return cls.portable_crack_output_dir(value)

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
