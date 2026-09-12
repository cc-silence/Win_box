"""按目标尝试与逻辑字典来源保存完成事实，与部分恢复的文件版本校验分离。"""

import hashlib
import os
from pathlib import Path


class DictionaryCompletion:
    """只读校验或原子提交已穷尽记录；调用方必须先确认正常结束且未取消。"""

    def __init__(self, plan, provenance):
        identity = (os.path.normcase(str(Path(plan.hash_file).resolve())), plan.session_name, provenance)
        self.key = hashlib.sha256(repr(identity).encode("utf-8")).hexdigest()
        self.path = plan.session_dir / f"dictionary-{self.key}.exhausted"

    def exists(self):
        """返回完成记录是否存在；损坏记录明确报错，不据此跳过。"""
        if not self.path.exists():
            return False
        if (not self.path.is_file() or self.path.stat().st_size != len(self.key)
                or self.path.read_text(encoding="ascii") != self.key):
            raise ValueError(f"字典完成记录无效：{self.path}，请检查会话文件。")
        return True

    def commit(self):
        """在现有会话目录原子发布完成事实，不改配置或部分检查点。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        try:
            with temporary.open("w", encoding="ascii") as saved:
                saved.write(self.key)
                saved.flush()
                os.fsync(saved.fileno())
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)
