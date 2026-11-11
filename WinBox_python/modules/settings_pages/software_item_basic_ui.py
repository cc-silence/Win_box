"""软件下载项编辑弹窗的基础设置区 UI 构建。

主要作用：集中创建基础设置分组的布局和用户提示，降低 SoftwareItemDialog 主类体积。
输入参数：dialog 是 SoftwareItemDialog 实例；section 是基础设置折叠分组。
返回值：无。
副作用：修改 section 内布局并设置基础控件 tooltip，不读写配置、不执行文件操作。
调用限制：dialog 必须已经创建基础字段控件后调用。
"""

from PySide6.QtWidgets import QHBoxLayout, QLabel

from .dialog_form_helpers import form_row, path_row


def build_basic_settings_ui(dialog, section):
    """构建基础设置区字段布局。

    参数：dialog 提供基础输入控件；section 是目标折叠分组。
    返回值：无。
    副作用：向 section 添加控件和布局。
    """
    section.addWidget(dialog.enabled_check)
    section.addLayout(form_row(dialog, "软件名称", dialog.name_input))
    section.addLayout(path_row(dialog, "图标文件", dialog.icon_input, dialog.icon_button))
    section.addLayout(form_row(dialog, "", dialog.invert_icon_check))
    section.addLayout(path_row(dialog, "获取脚本", dialog.script_input, dialog.script_button))
    download_mode_row = QHBoxLayout()
    download_mode_row.setContentsMargins(0, 0, 0, 0)
    download_mode_row.setSpacing(4)
    download_mode_row.addWidget(dialog.direct_mode_check)
    download_mode_row.addWidget(dialog.proxy_mode_check)
    download_mode_row.addWidget(QLabel("默认", dialog))
    download_mode_row.addWidget(dialog.default_download_mode_combo)
    download_mode_row.addWidget(dialog.download_mode_switch_notice_check)
    download_mode_row.addStretch()
    section.addLayout(form_row(dialog, "下载方式", download_mode_row))

    dialog.download_mode_notice_row = form_row(dialog, "提示内容", dialog.download_mode_switch_notice_input)
    section.addLayout(dialog.download_mode_notice_row)

    section.addLayout(form_row(dialog, "", dialog.custom_download_location_check))
    dialog.custom_download_mode_row = form_row(dialog, "位置模式", dialog.custom_download_mode_combo)
    section.addLayout(dialog.custom_download_mode_row)
    dialog.custom_download_path_row = path_row(dialog, "下载位置", dialog.custom_download_path_input, dialog.custom_download_path_button)
    section.addLayout(dialog.custom_download_path_row)

    arch_row = QHBoxLayout()
    arch_row.setContentsMargins(76, 0, 0, 0)
    arch_row.setSpacing(18)
    arch_row.addWidget(dialog.x64_check)
    arch_row.addWidget(dialog.x86_check)
    arch_row.addStretch()
    section.addLayout(form_row(dialog, "架构", arch_row))
    section.addLayout(form_row(dialog, "", dialog.allow_powershell_check))
    section.addLayout(form_row(dialog, "备注", dialog.notes_input))


def set_basic_settings_tooltips(dialog):
    """设置基础设置区的用户提示。

    参数：dialog 提供基础输入控件。
    返回值：无。
    副作用：修改控件 tooltip 和下拉项 tooltip，不修改配置。
    """
    dialog.name_input.setToolTip("下载项在主界面和软件配置列表中显示的名称。建议写成软件真实名称。")
    dialog.icon_input.setToolTip(
        "可选。请先把图标放到 WinBox 的 images 目录内，再点击选择。"
        "WinBox 不会自动复制或改名图标文件。"
    )
    dialog.invert_icon_check.setToolTip(
        "勾选后，在暗色主题下该图标会自动反转颜色（RGBA 各通道 255 - 原值），"
        "使深色图标在暗色背景上也能看清。亮色主题下不受影响。"
    )
    dialog.script_input.setToolTip(
        "必填。这个脚本负责获取最新版本号和下载链接，支持 .py 或 .bat。"
        "请先把脚本放到 user_scripts 目录内，再点击选择；完整 JSON 格式见“脚本开发帮助文档”。"
    )
    dialog.direct_mode_check.setToolTip("勾选后允许该软件使用真正直连。直连失败时不会自动改用代理。")
    dialog.proxy_mode_check.setToolTip("勾选后允许该软件使用 WinBox 代理或系统代理。代理开关关闭时不能检测或下载。")
    dialog.default_download_mode_combo.setToolTip("同时允许直连和代理时，下载页面默认使用的方式。只允许一种方式时会自动确定，不能修改。")
    dialog.download_mode_switch_notice_check.setToolTip("开启后，用户切换下载方式或点击“切换代理”前会先看到下面的提示内容。")
    dialog.download_mode_switch_notice_input.setToolTip("显示给用户的切换提示。用户可在确认弹窗中勾选“本软件不再询问”，该选择只保存到当前 Windows 用户。")
    dialog.enabled_check.setToolTip("关闭后这个下载项仍保留在配置里，但主窗口后续不会显示或执行它。")
    dialog.notes_input.setToolTip("可选。写给维护者看的备注，例如官网地址、更新注意事项或脚本来源。")
    dialog.x64_check.setToolTip(
        "勾选后提供 64 位下载。两个架构都勾选时，下载页会按当前系统自动选择默认架构。"
    )
    dialog.x86_check.setToolTip(
        "勾选后提供 32 位下载。两个架构都勾选时仍可在下载页临时切换架构。"
    )
    dialog.allow_powershell_check.setToolTip(
        "仅当获取脚本使用 BAT 时有效。勾选后 WinBox 会临时放行系统 PowerShell 联网，"
        "脚本执行完成后自动清理规则。如果你用 WinBox 内置 Python 脚本，不需要勾这个。"
    )
