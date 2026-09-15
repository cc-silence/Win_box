"""字典完成统计的共享显示口径，不从日志文本反推数量。"""


def skipped_summary(result):
    """旧结果缺失的编码行统计明确显示未记录，不伪造为零。"""
    duplicate = result.get("duplicate_files", 0)
    unavailable = len(result.get("skipped_sources", ()))
    bad_lines = result.get("skipped_lines")
    encoding = f"{bad_lines} 行" if bad_lines is not None else "未记录"
    return f"跳过重复字典 {duplicate} 个；跳过不可用字典 {unavailable} 个；编码出错跳过：{encoding}。"
