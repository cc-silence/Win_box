"""更新后的归档结果提示和文件定位，不在界面线程读取压缩内容。"""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.settings_pages.settings_widgets import create_settings_button


def show_archive_result(presenter, result):
    """成功后提供打开位置；失败明确告知更新和压缩各自结果。"""
    path = Path(result.get('archive_path') or '.')
    success = result.get('status') == 'applied' and bool(result.get('archive_path')) and path.is_absolute() and path.suffix.lower() == '.zip' and path.is_file()
    owner = presenter._owner()
    dialog = FramelessDialog('压缩完成' if success else '更新与压缩结果', owner, inherit_parent_stylesheet=False)
    apply_common_dialog_theme(dialog, owner)
    dialog.set_scaled_size((460, 180), (600, 190))
    from modules.ui_scale_manager import UiScaleManager
    UiScaleManager.for_widget(dialog).bind_layout(
        dialog.content_layout, margins=(16, 12, 16, 8), spacing=8)
    dialog.content_layout.setAlignment(Qt.AlignTop)
    message = ('更新后的 WinBox 已压缩到桌面，压缩包内的副本已开启主机模式。\n\n' + str(path) if success else
               ('WinBox 已更新，但未能完成桌面压缩。\n' if result.get('status') == 'applied' else '更新未完成，未生成压缩包。\n') + str(result.get('archive_error') or result.get('error') or '压缩包已被移动或删除。'))
    label = QLabel(message, dialog); label.setWordWrap(True); label.setTextFormat(Qt.PlainText)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    dialog.content_layout.addWidget(label)
    if success:
        locate = create_settings_button('打开压缩包所在位置', dialog, 'primary')
        def reveal():
            from modules.platform_services.windows_shortcuts import select_file_in_explorer
            try: select_file_in_explorer(path)
            except (OSError, ValueError) as exc: label.setText(message + '\n\n' + str(exc))
        locate.clicked.connect(reveal); dialog.button_layout.addWidget(locate)
    close = create_settings_button('关闭', dialog, 'secondary')
    close.clicked.connect(dialog.accept); dialog.button_layout.addWidget(close)
    presenter.dialog = dialog; presenter._open_dialog()
