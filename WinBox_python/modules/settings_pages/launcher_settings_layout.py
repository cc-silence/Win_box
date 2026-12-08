"""常用脚本和命令设置网格的卡片生命周期与排列，尺寸变化复用已有控件。"""


class LauncherSettingsLayout:
    """管理一个设置网格的内容；仅数据或字体缩放变化时替换卡片。

    参数：grid 是拥有布局、条目和信号的设置网格；card_factory 创建其卡片。
    副作用：创建或释放网格子控件，不读取配置、不执行快捷操作。
    """

    def __init__(self, grid, card_factory):
        self._grid = grid
        self._card_factory = card_factory
        self._content_key = None
        self._layout_key = None
        self._cards = []
        self._buttons = {}

    def refresh(self):
        """按当前列数排列卡片；同一内容的连续尺寸事件不重新加载图标。"""
        grid = self._grid
        content_key = (grid._items_revision, grid._scale_signature)
        rebuild = content_key != self._content_key
        layout_key = (grid._columns, grid.width())
        if not rebuild and layout_key == self._layout_key:
            return

        layout = grid._grid_layout
        if rebuild or self._layout_key is None or layout_key[0] != self._layout_key[0]:
            while layout.count():
                item = layout.takeAt(0)
                if rebuild and item.widget() is not None:
                    item.widget().hide()
                    item.widget().deleteLater()
            if rebuild:
                self._cards = []
                self._buttons = {}
                for entry in grid._items:
                    card = self._card_factory(entry, grid, grid.metrics)
                    card.clicked.connect(grid.item_clicked)
                    card.double_clicked.connect(grid.item_double_clicked)
                    card.context_requested.connect(grid.context_requested)
                    self._cards.append(card)
            self._arrange()
        else:
            # 同列数下只调整横跨整行的分隔符，普通卡片尺寸和信号保持不变。
            self._resize_separators()

        self._content_key = content_key
        self._layout_key = layout_key
        grid.setMinimumHeight(layout.sizeHint().height())

    def _arrange(self):
        """保留现有分组顺序，每个分组末尾只放一个添加入口。"""
        grid = self._grid
        layout = grid._grid_layout
        columns = grid._columns
        row = col = 0

        def add_card(card):
            nonlocal row, col
            layout.addWidget(card, row, col)
            col += 1
            if col >= columns:
                row += 1
                col = 0

        def finish_group(cards, separator_id, show_empty=False):
            for card in cards:
                add_card(card)
            if not cards and not show_empty:
                return
            button = self._buttons.get(separator_id)
            if button is None:
                button = grid._create_add_button(
                    "在此分组添加快捷设置" if separator_id else "添加未分类快捷设置",
                    lambda checked=False, group_id=separator_id: grid.add_requested.emit(group_id),
                )
                self._buttons[separator_id] = button
            add_card(button)

        current_cards = []
        separator_id = None
        has_separator = False
        for card in self._cards:
            if card.item.is_separator:
                finish_group(current_cards, separator_id, separator_id is not None)
                if col:
                    row += 1
                    col = 0
                card.setFixedWidth(max(1, grid.width()))
                layout.addWidget(card, row, 0, 1, columns)
                row += 1
                separator_id = card.item.id
                current_cards = []
                has_separator = True
            else:
                current_cards.append(card)
        finish_group(current_cards, separator_id, has_separator or not grid._items)

    def _resize_separators(self):
        """分隔符随视口宽度伸缩，避免只在列数变化时更新而留下空白。"""
        for card in self._cards:
            if card.item.is_separator:
                card.setFixedWidth(max(1, self._grid.width()))
