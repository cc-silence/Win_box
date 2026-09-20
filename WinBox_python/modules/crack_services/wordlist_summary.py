"""字典完成统计的共享显示口径，不从日志文本反推数量。"""


def skipped_summary(result):
    """旧结果缺失的编码行统计明确显示未记录，不伪造为零。"""
    duplicate = result.get("duplicate_files", 0)
    unavailable = len(result.get("skipped_sources", ()))
    bad_lines = result.get("skipped_lines")
    encoding = f"{bad_lines} 行" if bad_lines is not None else "未记录"
    summary = f"跳过重复字典 {duplicate} 个；跳过不可用字典 {unavailable} 个；编码出错跳过：{encoding}。"
    if result.get("reference_skipped_lines", 0) > 0:
        summary += f" 参考字典另有 {result['reference_skipped_lines']} 行编码异常未参与比对（不计入目标移除行数）。"
    return summary


def reference_encoding_notice(result):
    """参考异常单独告知；旧检查点缺少明细时不捏造文件或行号。"""
    count = result.get("reference_skipped_lines", 0)
    if count <= 0:
        return ""
    lines = [f"参考字典跳过 {count} 行编码异常内容，后续行已继续读取。",
             "这些行未参与参考比对，目标中对应的密码可能保留；不计入目标移除行数，原字典未修改。"]
    recorded = 0
    for path, detail in result.get("reference_line_issues", {}).items():
        skipped = detail.get("skipped_lines", 0)
        if skipped <= 0:
            continue
        recorded += skipped
        samples = "、".join(map(str, detail.get("sample_lines", ())))
        lines.append(f"参考字典：{path}；异常跳过 {skipped} 行；行号示例：{samples or '未记录'}。")
    if count > recorded:
        lines.append(f"其中 {count - recorded} 行来自旧检查点，未记录文件和行号明细。")
    return "\n".join(lines)


def duplicate_source_notice(result):
    """完成弹窗列出全部已排除副本及代表来源，不截掉用户需要核对的名单。"""
    rows = result.get("duplicate_sources", ())
    heading = f"以下 {len(rows)} 个字典与其他字典内容完全相同，未参与去重，也未生成对应核对文件。原始文件未删除。"
    return heading + "\n\n" + "\n\n".join(
        f"{index}. {row['path']}\n重复于：{row['duplicate_of']}"
        for index, row in enumerate(rows, 1))
