"""Pure path policy excluding retired cracking resources from WinBox."""


def is_removed_crack_resource(path):
    parts = tuple(part.casefold() for part in str(path).replace("\\", "/").split("/") if part)
    if any(parts[i:i + 2] in (("config", "capture"), ("bin", "openwrt_compatible"),
                                   ("bin", "openwrt_signal"), ("bin", "openwrt_packages"),
                                   ("bin", "router_terminal")) for i in range(len(parts) - 1)):
        return True
    if parts and (parts[-1] in ("capture_settings.json", "packet_capture_dark.qss", "packet_capture_light.qss")
                  or parts[-1].startswith("capture_settings.")):
        return True
    if any(parts[i:i + 2] == ("bin", "hashcat") for i in range(len(parts) - 1)):
        return True
    if len(parts) >= 3 and parts[-3:-1] == ("config", "capture") and parts[-1].startswith("crack_"):
        return True
    if len(parts) >= 2 and parts[-2:] == ("config", "capture_settings.crack-state.json"):
        return True
    if "user_scripts" in parts:
        return parts[-1] in ("\u4e0b\u8f7d_hashcat.py", "hashcat_\u66f4\u65b0.bat") or (
            len(parts) >= 2 and parts[-2] == "__pycache__" and parts[-1].startswith("\u4e0b\u8f7d_hashcat."))
    return False


def filter_resource_toc(entries):
    return [entry for entry in entries if not is_removed_crack_resource(entry[0])]
