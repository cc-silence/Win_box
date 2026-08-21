"""代理设置页面 — 一级/二级代理参数编辑。

主要作用：在设置窗口里提供代理参数编辑界面，分为"一级代理"和"二级代理"两个固定区域，
每个区域包含 HTTP 和 SOCKS 的地址与端口输入框。

使用方式：
- build_proxy_page(window) 返回 BounceScrollArea 页面，window 是 SettingsWindow 实例。
- 两级代理始终启用，没有独立的启用/禁用开关。
- 一级代理优先使用，不可用时自动尝试二级代理。
"""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLineEdit

from .settings_widgets import (
    create_hint_label,
    create_separator,
    create_settings_scroll_page,
    create_settings_section_title,
    setup_proxy_input,
)


# 每个代理区域的表单字段：(label_text, placeholder, tooltip)
_PROXY_FIELDS = [
    ("HTTP 地址", "例如 127.0.0.1", "HTTP 代理服务器地址，一般是 127.0.0.1。"),
    ("HTTP 端口", "例如 1081", "HTTP 代理端口，例如 v2rayN 常见为 1081。端口填错会导致代理下载失败。"),
    ("SOCKS 地址", "例如 127.0.0.1", "SOCKS 代理服务器地址，一般是 127.0.0.1。"),
    ("SOCKS 端口", "例如 1080", "SOCKS 代理端口，常见为 1080。端口填错会导致代理连接失败。"),
]


def _build_proxy_section(parent, title, scale_manager):
    """构建一个代理区域的表单。

    参数：parent 是父控件；title 是区域标题（如"一级代理"）；scale_manager 用于间距缩放。
    返回值：dict，包含 group_label 和四个 QLineEdit 控件的引用。
    副作用：只创建控件，不读写配置。
    """
    section_label = create_settings_section_title(title, parent)

    form = QFormLayout()
    form.setContentsMargins(0, 0, 0, 0)
    form.setSpacing(scale_manager.px(10))

    inputs = {}
    for field_name, placeholder, tooltip in _PROXY_FIELDS:
        line_edit = QLineEdit(parent)
        setup_proxy_input(line_edit)
        line_edit.setPlaceholderText(placeholder)
        line_edit.setToolTip(tooltip)
        # 用 field_name 作为 key，如 "http_host"、"http_port"、"socks_host"、"socks_port"
        key = field_name.split()[0].lower() + "_" + field_name.split()[-1].lower()
        # 映射中文字段名到英文 key
        if "HTTP" in field_name and "地址" in field_name:
            key = "http_host"
        elif "HTTP" in field_name and "端口" in field_name:
            key = "http_port"
        elif "SOCKS" in field_name and "地址" in field_name:
            key = "socks_host"
        elif "SOCKS" in field_name and "端口" in field_name:
            key = "socks_port"
        inputs[key] = line_edit
        form.addRow(field_name, line_edit)

    return {"section_label": section_label, "form": form, "inputs": inputs}


def _collect_section_data(inputs):
    """从输入框收集数据为 dict。"""
    return {
        "http_host": inputs["http_host"].text().strip(),
        "http_port": inputs["http_port"].text().strip(),
        "socks_host": inputs["socks_host"].text().strip(),
        "socks_port": inputs["socks_port"].text().strip(),
    }


def _fill_section_data(inputs, data):
    """把数据填入输入框。"""
    inputs["http_host"].setText(str(data.get("http_host", "")))
    inputs["http_port"].setText(str(data.get("http_port", "")))
    inputs["socks_host"].setText(str(data.get("socks_host", "")))
    inputs["socks_port"].setText(str(data.get("socks_port", "")))


def build_proxy_page(window):
    """构建代理设置页面。

    参数：window 是 SettingsWindow 实例。
    返回值：BounceScrollArea 实例，已包含一级代理和二级代理的编辑界面。
    副作用：读取 proxy_config.json；设置窗口"确定"时写入磁盘。
    """
    # 代理页必须复用 SettingsWindow 的同一管理器。
    # 导入分享包会替换该实例的内存数据；若这里另建实例，表单会继续显示旧配置，
    # 点击"确定"还会把旧数据写回磁盘并覆盖导入内容。
    mgr = window.proxy_config_manager
    mgr._ensure_loaded()
    initial_data = copy.deepcopy(mgr.to_dict())
    dirty = False

    page, container, layout = create_settings_scroll_page(window.pages, spacing=8)

    # ── 一级代理 ──────────────────────────────────────────
    primary_section = _build_proxy_section(container, "一级代理", window.scale_manager)
    layout.addWidget(primary_section["section_label"])
    layout.addLayout(primary_section["form"])

    # ── 二级代理 ──────────────────────────────────────────
    layout.addWidget(create_separator(container))
    secondary_section = _build_proxy_section(container, "二级代理", window.scale_manager)
    layout.addWidget(secondary_section["section_label"])
    layout.addLayout(secondary_section["form"])

    # ── 说明文字 ──────────────────────────────────────────
    hint = create_hint_label(
        '修改参数后点击设置窗口"确定"保存。'
        '一级代理优先使用，不可用时自动尝试二级代理。',
        container,
    )
    layout.addWidget(hint)

    layout.addStretch()

    # ── 数据回调：设置窗口"确定"/"取消"/"导入"时由 settings_window 调用 ──

    def _save_all():
        """把当前输入框内容写入管理器并写盘。

        返回值：True 表示数据有变化且已写盘，False 表示无变化。
        副作用：写盘，更新 initial_data 快照。
        """
        nonlocal dirty, initial_data
        primary_data = _collect_section_data(primary_section["inputs"])
        secondary_data = _collect_section_data(secondary_section["inputs"])

        if primary_data != mgr.get_level("primary") or secondary_data != mgr.get_level("secondary"):
            dirty = True

        if not dirty:
            return False

        mgr.set_level("primary", primary_data)
        mgr.set_level("secondary", secondary_data)
        mgr.save()
        initial_data = copy.deepcopy(mgr.to_dict())
        dirty = False
        return True

    def _discard_all():
        """恢复打开设置前的配置，并刷新输入框。"""
        nonlocal dirty
        mgr.from_dict(initial_data)
        dirty = False
        _fill_section_data(primary_section["inputs"], mgr.get_level("primary"))
        _fill_section_data(secondary_section["inputs"], mgr.get_level("secondary"))

    def _replace_imported_data(data):
        """将导入的代理配置写入当前编辑会话并立即刷新输入框。

        参数：data 是分享包合并后的完整代理配置字典。
        副作用：替换共享管理器的内存数据、标记为待"确定"保存；
        不会直接写 proxy_config.json，因此点击"取消"仍可恢复打开设置前的内容。
        """
        nonlocal dirty
        mgr.from_dict(data)
        dirty = True
        _fill_section_data(primary_section["inputs"], mgr.get_level("primary"))
        _fill_section_data(secondary_section["inputs"], mgr.get_level("secondary"))

    # 注册回调到 window，供 settings_window 在确定/取消/导入时调用
    window._proxy_save_fn = _save_all
    window._proxy_discard_fn = _discard_all
    window._proxy_replace_imported_data = _replace_imported_data

    # ── 初始加载 ────────────────────────────────────────
    _fill_section_data(primary_section["inputs"], mgr.get_level("primary"))
    _fill_section_data(secondary_section["inputs"], mgr.get_level("secondary"))

    return page
