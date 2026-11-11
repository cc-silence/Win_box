# software_item_dialog_data.py
# 下载项编辑弹窗的数据校验和路径解析函数，与对话框 UI 代码分离。
# 这些函数不依赖 Qt 控件，接收纯数据字典和配置管理器，方便测试和复用。

from pathlib import Path

def validate_update_config(update, config_manager):
    # 只校验"保存后一定会导致配置不可用"的问题。
    # 实际执行更新时的更多校验，后续由更新执行器在运行前再次检查。
    strategy = update.get("strategy", "download_only")
    if strategy in {"extract_copy", "multi_target_copy"} and not update.get("target_dirs"):
        return "当前更新方式需要至少填写一个目标位置。"
    if strategy == "external_script":
        raw = str(update.get("update_script", "") or "").strip()
        source = config_manager.resolve_path(raw) if raw else None
        if not source or not source.is_file() or source.suffix.lower() not in {".bat", ".cmd", ".py"}:
            return "请选择存在的 BAT、CMD 或 Python 外置更新脚本。"
    if strategy == "custom_script":
        message = validate_script_path(update.get("update_script"), "自定义更新脚本", config_manager)
        if message:
            return message
    if not update.get("display_position_id"):
        return "请选择更新页面显示位置。"
    if update.get("check_process") and not update.get("process_names"):
        return "开启进程检查后，请填写需要检查的进程名称。"
    if update.get("backup_enabled") and not update.get("config_keep_paths"):
        return "开启配置备份后，请填写需要保留的配置文件或目录。"
    if update.get("pre_delete_enabled") and not update.get("pre_delete_paths"):
        return "开启更新前删除后，请填写需要删除的文件或目录。"
    if update.get("post_delete_enabled") and not update.get("post_delete_paths"):
        return "开启更新后删除后，请填写需要删除的文件或目录。"
    if update.get("copy_extra_files") and not update.get("extra_copy_rules"):
        return "开启额外文件复制后，请填写复制规则。"
    if update.get("add_firewall_rules") and not update.get("firewall_rule_paths"):
        return "开启更新后添加防火墙规则后，请填写需要放行的 EXE 文件。"
    if update.get("add_firewall_rules"):
        for raw_path in update.get("firewall_rule_paths", []):
            text = str(raw_path or "").strip()
            if Path(text).suffix.lower() != ".exe":
                return f"防火墙程序必须是 .exe 文件：{text}"
            portable_or_absolute = Path(text).is_absolute() or text.startswith("{")
            if strategy == "custom_script" and not portable_or_absolute:
                return "自定义更新脚本的防火墙程序没有目标目录可供解析，请填写绝对路径或可移植路径。"
            if strategy == "run_installer" and not update.get("install_dir") and not portable_or_absolute:
                return "安装器更新未填写安装目录时，防火墙程序必须使用绝对路径或可移植路径。"
    if update.get("run_post_script"):
        message = validate_script_path(update.get("post_script"), "更新后脚本", config_manager)
        if message:
            return message
    return ""


def validate_version_check_config(version_check, config_manager):
    # 只校验保存后一定无法使用的配置。
    # 后续真正检测版本时，还会针对文件内容、正则匹配结果等做运行时校验。
    method = version_check.get("method", "none")
    if method == "manual" and not version_check.get("manual_version"):
        return "手动填写当前版本时，请填写当前版本号。"
    if method == "exe":
        exe_path_text = version_check.get("exe_path", "").strip()
        if not exe_path_text:
            return "读取 EXE 文件版本时，请填写 EXE 文件路径。"
        if config_manager.resolve_path(exe_path_text).suffix.lower() != ".exe":
            return "读取 EXE 文件版本时，目标文件必须是 .exe 后缀。"
    if method == "file":
        version_file = config_manager.resolve_path(version_check.get("version_file", ""))
        if not version_file.exists() or not version_file.is_file():
            return "读取版本文件时，请选择存在的版本文件。"
        if not version_check.get("version_pattern"):
            return "读取版本文件时，请填写用于提取版本号的正则规则。"
    if method == "script":
        return validate_script_path(version_check.get("version_script"), "当前版本检测脚本", config_manager)
    return ""


def validate_script_path(raw_path, label, config_manager):
    script_path = config_manager.resolve_path(raw_path)
    if not script_path.exists() or not script_path.is_file():
        return f"{label}必须存在。"
    if not config_manager.script_type_from_path(script_path):
        return f"{label}必须是 .py 或 .bat 文件。"
    try:
        config_manager.prepare_script_path(script_path, label, required=True)
    except ValueError as error:
        return str(error)
    return ""


def resolve_text_path(value, config_manager):
    text = str(value or "").strip()
    if not text:
        return ""
    return str(config_manager.resolve_path(text))


def lines_to_text(values, config_manager, resolve_paths=False):
    lines = []
    for value in values or []:
        text = str(value or "").strip()
        if not text:
            continue
        if resolve_paths and "=>" in text:
            source, target = text.split("=>", 1)
            lines.append(f"{resolve_text_path(source, config_manager)} => {resolve_text_path(target, config_manager)}")
        else:
            lines.append(resolve_text_path(text, config_manager) if resolve_paths else text)
    return "\n".join(lines)


def text_to_lines(text):
    return [line.strip() for line in str(text or "").splitlines() if line.strip()]
