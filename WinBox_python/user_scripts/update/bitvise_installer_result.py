"""依据 Bitvise 官方 -help-codes 翻译安装结果；1～63 为完成但带警告。"""


def installer_warning_message(code, output):
    """返回本次安装的中文警告；不掩盖大于 63 的失败码，不修改系统设置。"""
    if not 1 <= code <= 63:
        return ""
    text = str(output or "").casefold()
    warnings = []
    if code & 16:
        warnings.append("部分功能需重启 Windows 后生效")
    if code & 4:
        warnings.append("旧配置未能完整升级或导入，请检查原有配置")
    if code & 2:
        warnings.append("激活码未被接受")
    if code & 1:
        if "adding directory to system's %path% failed" in text:
            warnings.append("系统命令搜索路径（PATH）未写入，直接在命令行输入程序名可能找不到程序")
        if "removing registry key" in text and "windows error 5" in text:
            warnings.append("清理旧文件关联时遇到权限限制")
        if "winfsp is already installed" in text:
            warnings.append("文件挂载驱动已存在，未重复安装")
        if not warnings:
            warnings.append("部分附属设置未完成，请查看安装日志")
    if not warnings:
        warnings.append(f"安装器报告警告（代码 {code}），请查看安装日志")
    if "installation directory is insecure" in text:
        warnings.append("安装目录的上级目录权限较宽")
    return "主程序安装完成，但有提示：" + "；".join(warnings)
