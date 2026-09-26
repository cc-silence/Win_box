"""Task preferences, UI state and independent dual-copy storage."""
import copy
import functools
import json
from pathlib import Path
from modules.config_manager import APP_DIR_TOKEN, CONFIG_DIR, USER_DOWNLOADS_TOKEN, make_portable_path, resolve_portable_path
from modules.config_services.config_store import ConfigPair, user_config_dir
from modules.config_services.verified_result_paths import PATH_FIELDS, bounded_paths
CRACK_UI_KEYS = frozenset({"last_tab", "settings_splitter_sizes", "info_splitter_sizes", "dictionary_table_height"})
WORDLIST_UI_KEYS = frozenset({"input_table_height", "splitter_sizes"})


@functools.lru_cache(maxsize=8192)
def _cached_portable_optional_path(text):
    stripped = text.strip()
    if not stripped or stripped.startswith("{"):
        return stripped
    return make_portable_path(stripped)

class CaptureSettingsManager:
    DEFAULTS = {"crack": {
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
            "gpu_dictionary_batch": True,
            "cpu_threads": 0,
            "rest_enabled": False,
            "rest_interval_minutes": 30,
            "rest_duration_minutes": 5,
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
            "output_dir": f"{USER_DOWNLOADS_TOKEN}\\跑包",
            "auto_open_dir": True,
            "notify_on_cracked": True,
            "wordlist_tools": {
                "after_action": "none",
                "input_table_height": 210,
                "operation": "auto", "inputs": [],
                "target": "", "targets": [], "compare_inner_dedup": False,
                "dedup_prefer_large": False,
                "save_removed": False,
                "performance": "balanced", "splitter_sizes": [825, 375],
                "output_dir": f"{USER_DOWNLOADS_TOKEN}\\字典去重",
                "memory_mb": 512, "split_mode": "parts",
                "split_parts": 2, "split_size_mb": 100,
                "filter_length": True, "min_length": 8, "max_length": 64,
                "filter_chinese": True,
                "resume_dir": "",
            },
        }}

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else CONFIG_DIR / "tasks" / "crack_settings.json"
        self._split = path is None
        self._primary_dir = user_config_dir() / "tasks" if self._split else self.path.parent
        self._mirror_dir = CONFIG_DIR / "tasks" if self._split else self.path.parent
        self._written = {}

    def _pair(self, name):
        return ConfigPair(self._primary_dir / (name + ".json"), self._mirror_dir / (name + ".json"))

    def crack_state_paths(self):
        return self._primary_dir / "crack_state.json", self._mirror_dir / "crack_state.json"

    def storage_hint(self):
        return str(self._primary_dir) + " / " + str(self._mirror_dir)

    def load(self):
        settings = self._pair("crack_settings").read_newest_json() if self._split else self._read_json_file(self.path)
        ui = self._read_json_file(self._mirror_dir / "crack_ui.json")
        if not self._split and isinstance(settings, dict):
            settings = settings.get("crack", settings)
        result = self.normalize({"crack": self._merge_crack_section(settings, ui)})
        self._saved_payload = copy.deepcopy(result)
        self._written = dict(zip(("crack_settings", "crack_ui"), self._split_crack_section(result["crack"])))
        return result

    def save(self, data):
        result = self.normalize(data)
        snapshot = dict(zip(("crack_settings", "crack_ui"), self._split_crack_section(result["crack"])))
        for name, content in snapshot.items():
            paths = ((self._pair(name).primary, self._pair(name).mirror)
                     if name == "crack_settings" and self._split
                     else (self.path if name == "crack_settings" else self._mirror_dir / (name + ".json"),))
            if self._written.get(name) == content and all(path.is_file() for path in paths):
                continue
            if name == "crack_settings" and self._split:
                self._pair(name).write_json(content)
            else:
                path = self.path if name == "crack_settings" else self._mirror_dir / (name + ".json")
                self._write_json_file(path, content)
            self._written[name] = copy.deepcopy(content)
        self._saved_payload = copy.deepcopy(result)
        return result

    def normalize(self, data):
        result = copy.deepcopy(self.DEFAULTS)
        value = data.get("crack") if isinstance(data, dict) else None
        if isinstance(value, dict):
            result["crack"].update({key: value[key] for key in result["crack"] if key in value})
        crack = result["crack"]
        crack["last_tab"] = crack.get("last_tab") if crack.get("last_tab") in {"settings", "dictionary", "tools", "history"} else "work"
        crack["wordlist_tools"] = self.normalize_wordlist_tools(crack.get("wordlist_tools"))
        crack["hashcat_path"] = self._portable_optional_path(crack.get("hashcat_path"))
        crack["compute_mode"] = crack.get("compute_mode") if crack.get("compute_mode") in {"cpu", "gpu"} else "gpu"
        crack["gpu_device"] = str(crack.get("gpu_device", "") or "").strip()[:64]
        crack.update(self.normalize_gpu_settings(crack))
        for key in ("mask_ssid_column", "mask_bssid_column"):
            crack[key] = self._bool(crack.get(key), False)
        crack["workload"] = self._clamp_int(crack.get("workload"), 1, 4, 3)
        crack["gpu_dictionary_batch"] = self._bool(crack.get("gpu_dictionary_batch"), self.DEFAULTS["crack"]["gpu_dictionary_batch"])
        crack["cpu_threads"] = self._clamp_int(crack.get("cpu_threads"), 0, 64, 0)
        crack.update(self.normalize_rest_settings(crack))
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
        crack["notify_on_cracked"] = self._bool(crack.get("notify_on_cracked"), True)
        crack.pop("targets", None)
        return result

    @classmethod
    def normalize_rest_settings(cls, data):
        """休息偏好在界面回显、配置保存和队列启动时共用同一边界。"""
        data = data if isinstance(data, dict) else {}
        return {
            "rest_enabled": cls._bool(data.get("rest_enabled"), False),
            "rest_interval_minutes": cls._clamp_int(data.get("rest_interval_minutes"), 1, 1440, 30),
            "rest_duration_minutes": cls._clamp_int(data.get("rest_duration_minutes"), 1, 1440, 5),
        }

    @staticmethod
    def _read_json_file(path):
        """读普通 JSON 文件；缺失或损坏返回 None。"""

        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    @classmethod
    def _write_json_file(cls, path, payload):
        """原子写普通 JSON 文件（单存界面偏好用）。"""

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(path.suffix + ".tmp")
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp_path.replace(path)

    @staticmethod
    def _split_nested(data, ui_keys):
        """把含界面键的嵌套字典拆成（设置部分，界面部分）。"""

        data = data if isinstance(data, dict) else {}
        return ({key: value for key, value in data.items() if key not in ui_keys},
                {key: data[key] for key in ui_keys if key in data})

    @classmethod
    def _split_crack_section(cls, crack):
        """跑包整节拆成（设置，界面）；targets 是状态存储专属，这里直接丢弃。"""

        crack = crack if isinstance(crack, dict) else {}
        settings = {key: value for key, value in crack.items()
                    if key not in CRACK_UI_KEYS and key not in {"targets", "handshake_conversion"}}
        ui = {key: crack[key] for key in CRACK_UI_KEYS if key in crack}
        tools_settings, tools_ui = cls._split_nested(crack.get("wordlist_tools"), WORDLIST_UI_KEYS)
        settings["wordlist_tools"] = tools_settings
        ui["wordlist_tools"] = tools_ui
        return settings, ui

    @classmethod
    def _merge_crack_section(cls, settings, ui):
        """设置与界面两片拼回整节（不含 targets，目标只由状态存储读写）。"""

        merged = dict(settings) if isinstance(settings, dict) else {}
        for key, value in (ui if isinstance(ui, dict) else {}).items():
            if key == "wordlist_tools":
                base = merged.get(key)
                merged[key] = dict(base if isinstance(base, dict) else {})
                merged[key].update(value if isinstance(value, dict) else {})
            else:
                merged[key] = value
        merged.pop("targets", None)
        return merged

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

        if tab not in {"work", "settings", "dictionary", "tools", "history"}:
            raise ValueError("无效的跑包标签位置。")
        settings = self.load()
        settings["crack"]["last_tab"] = tab
        self.save(settings)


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
        """统一工具偏好；自动去重按保留优先级排序，默认优先保留小文件。"""
        data = copy.deepcopy(cls.DEFAULTS["crack"]["wordlist_tools"])
        if isinstance(value, dict):
            data.update({key: value[key] for key in data if key in value})
        data["input_table_height"] = cls._clamp_int(data["input_table_height"], 160, 2000, 210)
        for key in ("filter_length", "filter_chinese", "dedup_prefer_large", "save_removed"):
            data[key] = cls._bool(data[key], cls.DEFAULTS["crack"]["wordlist_tools"][key])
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
        data["output_dir"] = cls.conversion_path(cls._updated_default_output(data["output_dir"], wordlist=True), portable=True)
        data["resume_dir"] = cls.conversion_path(data["resume_dir"], portable=True)
        return data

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
    def portable_crack_output_dir(cls, value):
        """把跑包最终根目录保存为便携路径。"""
        return make_portable_path(cls.normalized_crack_output_dir(value))

    @classmethod
    def _portable_crack_output_path(cls, value):
        """配置标准化使用独立的跑包目录政策。"""
        return cls.portable_crack_output_dir(value)

    @staticmethod
    def _portable_optional_path(value):
        # 同一路径在全量序列化中反复出现；目录基准进程内不变，直接记忆。
        return _cached_portable_optional_path(str(value or ""))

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

    @classmethod
    def normalized_crack_output_dir(cls, value):
        resolved = resolve_portable_path(cls._updated_default_output(value))
        suffix = cls.resolve_path(cls.DEFAULTS["crack"]["output_dir"]).name
        return resolved if resolved.name.casefold() == suffix.casefold() else resolved / suffix

    @classmethod
    def _updated_default_output(cls, value, *, wordlist=False):
        """只更新旧默认目录引用，不移动文件，也不改变用户自定义目录。"""
        default = cls.DEFAULTS["crack"]["wordlist_tools" if wordlist else "output_dir"]
        if wordlist:
            default = default["output_dir"]
        text = str(value or "").strip()
        old = USER_DOWNLOADS_TOKEN + "/跑包工具/" + ("字典" if wordlist else "跑包")
        if not text or resolve_portable_path(text) == resolve_portable_path(old):
            return default
        return text
