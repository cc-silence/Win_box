"""22000 记录准入校验与展示身份提取，不执行密码计算。"""

import re


def _parse_22000_line(line, number, enforce_mic):
    """校验单行 22000，返回 (规范行, SSID, BSSID)；enforce_mic 为假时跳过 MIC 检查。"""
    fields = line.split("*")
    reason = "字段、长度或十六进制内容无效"
    if len(fields) != 9 or fields[0] != "WPA" or fields[1] not in {"01", "02"}:
        raise ValueError(reason)
    for index, length in ((2, 32), (3, 12), (4, 12)):
        if not re.fullmatch(r"[0-9a-fA-F]{%d}" % length, fields[index]):
            raise ValueError(reason)
    if not re.fullmatch(r"(?:[0-9a-fA-F]{2}){1,32}", fields[5]):
        raise ValueError("SSID 必须为 1-32 字节")
    if fields[1] == "01":
        if any(fields[6:]):
            raise ValueError(reason)
    else:
        if (not re.fullmatch(r"[0-9a-fA-F]{64}", fields[6])
                or not re.fullmatch(r"(?:[0-9a-fA-F]{2}){99,256}", fields[7])
                or not re.fullmatch(r"[0-9a-fA-F]{2}", fields[8])):
            raise ValueError(reason)
        eapol = bytes.fromhex(fields[7])
        if eapol[1] != 3 or int.from_bytes(eapol[2:4], "big") + 4 != len(eapol):
            raise ValueError("EAPOL 类型或长度无效")
        if enforce_mic and any(eapol[81:97]):
            raise ValueError("EAPOL MIC 未清零，请从原始包重新导入")
    ssid = bytes.fromhex(fields[5]).decode("utf-8", errors="replace")
    ap = ":".join(fields[3][i:i+2] for i in range(0, 12, 2)).upper()
    return line, ssid, ap


def read_hash_records(path):
    """逐行校验并返回 (原文, SSID, BSSID)，拒绝空文件及损坏的结构。"""
    records = []
    total = 0
    with path.open("r", encoding="utf-8-sig") as handle:
        for number, raw in enumerate(iter(lambda: handle.readline(2049), ""), 1):
            total += len(raw)
            if len(raw) > 2048 or total > 8 * 1024 * 1024 or number > 20000:
                raise ValueError("22000 超过 8 MiB、20000 行或单行长度上限，请拆分后导入。")
            line = raw.strip()
            if not line:
                continue
            try:
                records.append(_parse_22000_line(line, number, True))
            except ValueError as exc:
                raise ValueError(f"22000 第 {number} 行：{exc}。请检查文件或从原始包重新导入。") from exc
    if not records:
        raise ValueError("22000 文件没有有效记录。")
    return records


def repair_22000_mic(text):
    """把旧版/第三方 22000 内嵌 EAPOL 的 MIC 字段清零，返回规范文本。

    只处理“除 MIC 外全部合法”的行：任一行有其他结构问题直接抛原始原因，
    不猜不补。返回 None 表示无需修复；调用方修复后必须重新走严格校验。
    """
    fixed = []
    repaired = False
    for number, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            parsed = _parse_22000_line(line, number, True)
            fixed.append(parsed[0])
            continue
        except ValueError as exc:
            if "MIC" not in str(exc):
                raise ValueError(f"22000 第 {number} 行：{exc}。请检查文件或从原始包重新导入。") from exc
        fields = line.split("*")
        eapol = bytearray(bytes.fromhex(fields[7]))
        eapol[81:97] = bytes(16)
        fields[7] = bytes(eapol).hex()
        fixed.append("*".join(fields))
        repaired = True
    if not fixed:
        raise ValueError("22000 文件没有有效记录。")
    if not repaired:
        return None
    return "\n".join(fixed) + "\n"
