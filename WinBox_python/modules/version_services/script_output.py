"""脚本输出解析工具。

主要作用：从用户脚本 stdout/stderr 文本中提取 JSON 对象，并生成普通用户可理解
的错误提示。

输入参数：脚本输出文本。

返回值：解析成功返回 dict；解析失败返回 None 或错误提示字符串。

副作用：无。只处理字符串，不执行脚本、不访问网络、不修改 UI。
"""

import json


def parse_script_output(output):
    """从脚本输出中提取 JSON 字典。

    不能使用简单的贪婪正则 ``\{.*\}``，因为脚本错误信息或备注里也可能出现
    花括号；逐个位置尝试 raw_decode 更稳，能找到第一个合法 JSON 对象。
    """

    if not output:
        return None
    decoder = json.JSONDecoder()
    for index, char in enumerate(output):
        if char != "{":
            continue
        try:
            value, _end = decoder.raw_decode(output[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def invalid_json_message(output):
    """生成脚本输出不是 JSON 时的可排查提示。"""

    snippet = (output or "").strip().replace("\r", " ").replace("\n", " ")[:300]
    if not snippet:
        return "输出不是有效 JSON：脚本没有输出内容"
    return f"输出不是有效 JSON：{snippet}"
