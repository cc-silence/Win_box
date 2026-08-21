"""配置分享包导入结果的统一统计模型。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ImportSummary:
    """汇总配置合并和资源写入的用户可见结果。

    配置与资源分开计数，避免把图标/脚本写入数量误称为“配置导入成功数”。
    """

    added: int = 0
    replaced: int = 0
    skipped: int = 0
    failed: int = 0
    ambiguous: int = 0
    type_conflicts: int = 0
    resources_added: int = 0
    resources_replaced: int = 0
    resources_skipped: int = 0
    resources_failed: int = 0

    @classmethod
    def from_merge(cls, summary):
        """把旧合并摘要转换为统一配置统计。"""
        summary = summary if isinstance(summary, dict) else {}
        return cls(
            added=int(summary.get("added", 0) or 0),
            replaced=int(summary.get("replaced", 0) or 0),
            skipped=int(summary.get("skipped", 0) or 0),
            failed=int(summary.get("failed", 0) or 0),
            ambiguous=int(summary.get("ambiguous", 0) or 0),
            type_conflicts=int(summary.get("type_conflicts", 0) or 0),
        )

    def add_resources(self, summary):
        """叠加一次资源事务的新增、覆盖和相同跳过数量。"""
        summary = summary if isinstance(summary, dict) else {}
        self.resources_added += int(summary.get("written", summary.get("added", 0)) or 0)
        self.resources_replaced += int(summary.get("replaced", 0) or 0)
        self.resources_skipped += int(summary.get("skipped", 0) or 0)
        self.resources_failed += int(summary.get("failed", 0) or 0)
        return self

    def merge(self, other):
        """把另一份 ImportSummary 累加到当前结果。"""
        if not isinstance(other, ImportSummary):
            return self
        for name in self.__dataclass_fields__:
            setattr(self, name, getattr(self, name) + getattr(other, name))
        return self

    def format_message(self, config_label="配置"):
        """生成统一的普通用户导入结果文案。"""
        lines = [
            f"{config_label}：新增 {self.added} 项，替换 {self.replaced} 项，跳过 {self.skipped} 项，失败 {self.failed} 项。",
            f"资源：新增 {self.resources_added} 个，覆盖 {self.resources_replaced} 个，相同跳过 {self.resources_skipped} 个，失败 {self.resources_failed} 个。",
        ]
        if self.ambiguous:
            lines.append(f"同名歧义 {self.ambiguous} 项已保留为新增，未自动覆盖。")
        if self.type_conflicts:
            lines.append(f"类型冲突 {self.type_conflicts} 项已保留为新增，未自动覆盖。")
        return "\n".join(lines)
