"""只统一用户 BAT 脚本的 CRLF 行尾，不改变脚本内容或编码。"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / "user_scripts"


def main():
    """把 user_scripts 下 BAT/CMD 的换行统一为 CRLF，并保留原始字节编码。"""

    changed = 0
    for path in ROOT.rglob("*"):
        if path.suffix.lower() not in {".bat", ".cmd"} or not path.is_file():
            continue
        raw = path.read_bytes()
        normalized = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", b"\r\n")
        if normalized != raw:
            path.write_bytes(normalized)
            changed += 1
    print(f"normalized={changed}")


if __name__ == "__main__":
    main()
