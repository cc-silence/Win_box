"""下载页表格布局管理器

主要作用：集中管理软件下载页表格缩放、默认列宽、剩余宽度填充和列宽持久化，
让 SoftwareDownloadPage 保留页面组装和事件入口，不继续堆表格布局细节。

使用方式：页面创建 DownloadTableLayoutManager(page) 实例，并把原页面方法
委托到此管理器。此模块会读取和写入 config/settings.ini 中的列宽配置。
"""

from PySide6.QtCore import QSize, QTimer
from PySide6.QtGui import QFont


class DownloadTableLayoutManager:
    """下载页表格布局管理器。

    输入参数：page 是 SoftwareDownloadPage 实例，管理器通过它访问 table、
    scale_manager、config_manager 和右侧信息面板控件。
    返回值：构造函数无返回值。
    副作用：apply_scale 会修改控件尺寸和字体；save_column_widths 会写配置文件。
    """

    def __init__(self, page):
        self._page = page

    def apply_scale(self):
        """按当前缩放比例刷新表格、按钮和右侧信息区尺寸。"""
        page = self._page
        scale = page.scale_manager
        if scale is None:
            return
        # 分类行使用线框展开符 + 文件夹的组合图标，需要比软件行图标略宽。
        # 软件行自己的 QLabel 仍保持 26px，避免改变下载项行的布局。
        page.table.setIconSize(QSize(scale.px(56), scale.px(32)))
        page.table.horizontalHeader().setDefaultSectionSize(scale.px(110))
        page.table.verticalHeader().setDefaultSectionSize(scale.px(52))
        # 不用 table.setStyleSheet("font: ...")，避免覆盖下载页 QSS 中的背景和单元格规则。
        page.table.setStyleSheet("")
        table_font = QFont(page._font_family())
        table_font.setPointSize(scale.pt(10))
        page.table.setFont(table_font)
        # 分类行的文字和行高是逐行创建的，不能只依赖 QTableWidget 的默认字体。
        for row in page.category_rows.values():
            item = page.table.item(row, 0)
            if item is not None:
                item.setFont(table_font)
                page.table.setRowHeight(row, scale.px(40))
        self.apply_default_column_widths()

        right_panel_max_width = scale.px(350)
        page.right_panel.setMaximumWidth(right_panel_max_width)
        page.info_panel.setMaximumWidth(right_panel_max_width)
        page.info_panel.info_box.setMinimumWidth(scale.px(220))
        page.info_panel.info_box.setMaximumWidth(right_panel_max_width)
        for button in (
            page.open_dir_btn,
            page.settings_btn,
            page.clear_info_btn,
            page.info_panel.zoom_out_btn,
            page.info_panel.zoom_in_btn,
        ):
            button.setIconSize(QSize(scale.px(18), scale.px(18)))
            button.setMinimumSize(QSize(scale.px(34), scale.px(32)))
        page.style_mgr._apply_styles()

    def apply_default_column_widths(self):
        """按默认值和用户保存值设置表格列宽。"""
        page = self._page
        scale = page.scale_manager
        px = scale.px if scale is not None else lambda value: value
        saved_widths = self.load_column_widths()
        defaults = {
            0: px(220),
            1: px(75),
            2: px(75),
            3: px(220),
            4: px(70),
            5: px(70),
            6: px(250),
        }
        page._applying_column_widths = True
        try:
            # 先设置固定列，避免架构/下载方式控件的尺寸测量反过来挤压可调列。
            column_order = (1, 2, 4, 5, 0, 3, 6)
            for column in column_order:
                default_width = defaults[column]
                page.table.setColumnWidth(column, saved_widths.get(column, default_width))
            self.fill_remaining_table_width()
        finally:
            page._applying_column_widths = False

    def fill_remaining_table_width(self):
        """调整表头列宽，确保状态列右边界贴住表格右侧。"""
        page = self._page
        if not hasattr(page, "table"):
            return
        header = page.table.horizontalHeader()
        fit_to_viewport = getattr(header, "fit_to_viewport", None)
        if fit_to_viewport:
            fit_to_viewport()

    def load_column_widths(self):
        """读取软件下载表格列宽配置。"""
        page = self._page
        config = page.config_manager.load()
        section = "software_download_table"
        if not config.has_section(section):
            return {}
        # 旧版本曾把自动补齐后的宽度写入配置，不能当成用户自定义宽度恢复。
        # 第 3 版为状态列预留更多空间；旧版保存的窄状态列不能覆盖新布局。
        if config.get(section, "widths_version", fallback="") != "3":
            return {}
        widths = {}
        for column in page._resizable_columns:
            value = config.get(section, f"column_{column}", fallback="").strip()
            try:
                width = int(value)
            except (TypeError, ValueError):
                continue
            if width >= 40:
                widths[column] = width
        return widths

    def schedule_column_width_save(self, logical_index, old_size, new_size):
        """列宽改变后延迟保存，避免拖动过程中频繁写 settings.ini。"""
        page = self._page
        header = page.table.horizontalHeader()
        if (
            page._applying_column_widths
            or getattr(header, "is_fitting_viewport", False)
            or logical_index not in page._resizable_columns
        ):
            return
        # 软件或文件名列被手动调整后，状态列仍需贴住表格最右侧。
        QTimer.singleShot(0, self.fill_remaining_table_width)
        page._column_width_save_timer.start(400)

    def save_column_widths(self):
        """保存软件下载表格列宽到 config/settings.ini。"""
        page = self._page
        config = page.config_manager.load()
        section = "software_download_table"
        if not config.has_section(section):
            config.add_section(section)
        config.set(section, "widths_version", "3")
        for column in page._resizable_columns:
            config.set(section, f"column_{column}", str(page.table.columnWidth(column)))
        page.config_manager.save(config)
