"""只复用已有计数的进度摘要；不读取字典或扫描结果文件。"""


def format_line_statistics(value):
    if not value:
        return ""
    read = f"已读取 {value['input_lines']:,} 行"
    kept = value.get("kept_lines")
    if kept is None:
        text = read + "；保留数待去重"
    else:
        label = {"provisional": "暂计保留", "confirmed": "已完成分区保留",
                 "final": "保留"}[value["kept_scope"]]
        text = read + f"；{label} {kept:,} 行"
    if "filtered_lines" in value:
        text += f"；规则过滤 {value['filtered_lines']:,} 行"
    return text


class PartitionLineStatistics:
    """完成分区计数增量汇总；活动分区最多等于工作进程数。"""

    def __init__(self, state):
        self.state = state
        self.completed = sum(sum(job["result"]["kept"].values())
                             for job in state["jobs"] if "result" in job)
        self.active = {}

    def update(self, job, value):
        if value["activity"] == "split":
            self.active.pop(job["id"], None)
        elif value.get("kept") is not None:
            self.active[job["id"]] = value["kept"]

    def finish(self, job, result):
        self.active.pop(job["id"], None)
        if "children" not in result:
            self.completed += sum(result["kept"].values())

    def snapshot(self):
        phase = self.state["phase"]
        return dict(input_lines=self.state["counts"]["input_lines"],
            kept_lines=None if phase == "partition" else self.completed + sum(self.active.values()),
            kept_scope="final" if phase in ("write", "ready") else
                       "provisional" if self.active else "confirmed")
