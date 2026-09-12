"""软件下载项编辑弹窗的版本检测区 UI 构建。

主要作用：集中创建当前版本检测方式、说明和各检测方法参数控件。
输入参数：dialog 是 SoftwareItemDialog 实例；section 是版本检测折叠分组；parent 是控件父对象。
返回值：无。
副作用：创建并布局版本检测控件，设置用户提示；不读写配置、不执行检测。
调用限制：dialog 必须已初始化 config_manager 等基础对象；版本配置收集仍由原 collector 负责。
"""

from PySide6.QtWidgets import QCheckBox, QLineEdit
from modules.common_widgets.combo_box import CommonComboBox as QComboBox

from ..common_widgets.path_list_editor import PathListEditor
from .dialog_form_helpers import create_dialog_path_input, form_row, path_row
from .settings_widgets import create_hint_label, create_inline_stack, create_warning_label
from .software_item_constants import VERSION_CHECK_METHODS


def build_version_check_ui(dialog, section, parent):
    """构建版本检测区全部控件和布局。

    参数：dialog 提供控件属性和表单 helper；section 是目标折叠分组；parent 是字段父控件。
    返回值：无。
    副作用：向 section 添加控件并创建版本检测参数页面。
    """
    version_hint = create_hint_label(
        "这里配置 WinBox 以后怎样知道本机当前安装的版本，用来和获取脚本返回的最新版本做比较。",
        parent,
    )
    section.addWidget(version_hint)

    dialog.version_method_combo = QComboBox(parent)
    for method_key, method in VERSION_CHECK_METHODS.items():
        dialog.version_method_combo.addItem(method["label"], method_key)
    dialog.version_method_combo.setToolTip("选择当前版本的获取方式。不确定时保持“ 不检测当前版本 ”。")
    section.addLayout(form_row(dialog, "检测方式", dialog.version_method_combo))

    dialog.version_description_label = create_hint_label("", parent)
    section.addWidget(dialog.version_description_label)
    dialog.version_notice_label = create_warning_label("", parent)
    section.addWidget(dialog.version_notice_label)

    dialog.version_method_stack, dialog.version_stack_pages = create_inline_stack(
        parent,
        VERSION_CHECK_METHODS,
    )
    section.addWidget(dialog.version_method_stack)

    dialog.manual_version_input = QLineEdit(parent)
    dialog.manual_version_input.setPlaceholderText("例如 1.2.3")
    dialog.manual_version_input.setToolTip("手动记录当前版本。以后软件更新后，需要同步修改这个值。")
    dialog.version_stack_pages["manual"][1].addLayout(
        form_row(dialog, "当前版本", dialog.manual_version_input)
    )

    dialog.version_exe_input = PathListEditor(
        parent,
        mode=PathListEditor.FILES_ONLY,
        placeholder="一行一个 EXE 路径，按顺序检测",
        tooltip=(
            "适合软件同时存在于多个目录的情况。WinBox 会从上到下依次尝试，"
            "第一个存在且能读取版本的 EXE 会作为当前版本。"
        ),
        minimum_height=82,
        file_caption="添加 EXE 文件",
        file_filter="程序文件 (*.exe);;所有文件 (*.*)",
        add_button_text="添加 EXE",
    )
    dialog.version_stack_pages["exe"][1].addLayout(
        form_row(dialog, "EXE 文件", dialog.version_exe_input)
    )

    dialog.allow_cli_fallback_check = QCheckBox(
        "允许运行 --version 命令获取版本", parent
    )
    dialog.allow_cli_fallback_check.setToolTip(
        "勾选后，如果 PE 文件版本资源不存在（Go 编译的程序通常如此），"
        "会尝试运行 EXE 的 --version 或 version 命令获取版本号。"
        "适合 xray、naiveproxy 等 Go 语言编译的软件。默认开启。"
    )
    dialog.version_stack_pages["exe"][1].addLayout(
        form_row(dialog, "", dialog.allow_cli_fallback_check)
    )

    dialog.version_file_input, dialog.version_file_button = create_dialog_path_input(
        parent,
        "选择文件",
        tooltip="选择保存版本号的文本文件，例如 version.txt、config.json、package.json。",
    )
    dialog.version_pattern_input = QLineEdit(parent)
    dialog.version_pattern_input.setPlaceholderText("例如 version\\s*[:=]\\s*([0-9.]+)")
    dialog.version_pattern_input.setToolTip(
        "这里填写正则表达式，必须用一组小括号捕获版本号。WinBox 会取第一个括号里的内容作为当前版本。"
    )
    dialog.version_stack_pages["file"][1].addLayout(
        path_row(dialog, "版本文件", dialog.version_file_input, dialog.version_file_button)
    )
    dialog.version_stack_pages["file"][1].addLayout(
        form_row(dialog, "正则规则", dialog.version_pattern_input)
    )

    dialog.version_script_input, dialog.version_script_button = create_dialog_path_input(
        parent,
        "选择脚本",
        tooltip=(
            "自定义当前版本检测脚本，支持 .py 或 .bat。脚本必须输出 JSON，"
            "至少包含 success: true 和非空 version；不要只输出纯文本版本号。"
        ),
    )
    dialog.version_stack_pages["script"][1].addLayout(
        path_row(dialog, "版本脚本", dialog.version_script_input, dialog.version_script_button)
    )
