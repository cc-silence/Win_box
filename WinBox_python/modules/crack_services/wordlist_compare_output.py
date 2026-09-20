"""对比核对文件：按目标保留移除行的原字节，与主结果共用事务边界。"""

from .wordlist_encoding import BOMS, validate_marked_output
from .wordlist_partition_files import AppendFiles, safe


def audit_names(names):
    """沿用去重结果的同名消歧编号，不为整份跳过的字典生成核对文件。"""
    return {index: {"duplicates": "去掉的重复密码/重复_" + name[3:],
                    "filtered": "过滤掉的密码/过滤_" + name[3:]}
            for index, name in names.items()}


def output_names(state):
    """列出本任务全部承诺输出，旧检查点没有核对名单时仍可继续。"""
    return [*state["names"].values(),
            *(name for pair in state.get("audit_names", {}).values() for name in pair.values())]


class CompareAudit:
    """最多两个缓冲追加流；所有长度由外层 SQLite 检查点确认。"""

    def __init__(self, root, state):
        self.root, self.state = root, state
        names = {name for pair in state["audit_names"].values() for name in pair.values()}
        self.files = AppendFiles(root, {name: size for name, size in state["sizes"].items()
                                       if name in names}, maximum=2)
        self.current = {}
        self.bom = b""

    def begin(self, index, bom):
        """打开当前目标的两类输出；空核对文件也参与恢复完整性校验。"""
        self.current = self.state["audit_names"][str(index)]
        self.bom = bom
        for name in self.current.values():
            if name not in self.files.sizes:
                self.files.append(name, b"")

    def write(self, kind, raw):
        """保留每次移除及原行序；过滤文件可含异常字节，不做二次清洗。"""
        name = self.current[kind]
        if not self.files.sizes[name]:
            if self.bom:
                self.files.append(name, self.bom)
            elif kind == "duplicates" and any(raw.startswith(bom) for bom, _, _ in BOMS):
                self.files.append(name, b"\xef\xbb\xbf")
                self.state.setdefault("audit_marked", []).append(name)
        self.files.append(name, raw)

    def validate(self, control):
        """仅校验人为补头的重复文件；异常过滤行必须原样保留。"""
        marked = self.state.get("audit_marked", ())
        for name in self.current.values():
            if name in marked:
                self.files.sync()
                validate_marked_output(safe(self.root, name), control)

    def sync(self):
        """先将核对内容刷盘，再允许外层提交计数、偏移和文件长度。"""
        return self.files.sync()

    def close(self):
        """关闭尚未提交的追加流；下次恢复按旧检查点撤回这些尾部。"""
        self.files.close()
