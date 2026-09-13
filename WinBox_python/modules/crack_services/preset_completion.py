"""用冻结来源清单和已穷尽字典证明预设完成，不从目标终态推断。"""

from pathlib import Path
import os

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .dictionary_availability import path_key
from .dictionary_completion import DictionaryCompletion


class PresetCompletion:
    """每目标持有证明集合；每个字典完成后只发布新增的预设 ID。"""

    def __init__(self, plan, settings, roots, callback):
        self.plan, self.callback = plan, callback
        self.pending = {}
        self.completed_paths = set()
        selected = set(settings["selected_dictionary_presets"])
        for preset in settings["dictionary_presets"]:
            if preset["id"] not in selected:
                continue
            paths = set()
            complete = True
            for source in preset["dictionaries"]:
                if not source["enabled"]:
                    continue
                root = path_key(CaptureSettingsManager.resolve_path(source["path"]))
                members = roots.get(root, ())
                excluded = {path_key(CaptureSettingsManager.resolve_path(p)) for p in source.get("excluded_paths", ())}
                members = {p for p in members if not any(p == e or p.startswith(e + os.sep) for e in excluded)}
                complete &= bool(members) and root not in plan.skipped_sources
                paths.update(members)
            if complete and paths:
                self.pending[preset["id"]] = paths

    def update(self):
        """仅已落盘的稳定完成标记算证据；失败、取消和部分命中不补记。"""
        done = []
        checked = {path: True for path in self.completed_paths}
        for identity, paths in self.pending.items():
            for path in paths:
                if path not in checked:
                    checked[path] = path not in self.plan.skipped_sources and DictionaryCompletion(
                        self.plan, (os.path.normcase(str(Path(path).resolve())), "")).exists()
                    if checked[path]:
                        self.completed_paths.add(path)
            if all(checked[path] for path in paths):
                done.append(identity)
        for identity in done:
            del self.pending[identity]
        if done:
            self.callback(tuple(done))
