"""系统清理页面：公共主题和进度组件，页面不直接删除文件。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout,
    QLabel, QPushButton, QVBoxLayout)
from modules.cleanup_services.catalog import SPECS
from .cleanup_tree import CleanupTree
from modules.cleanup_services.controller import CleanupController
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.common_widgets.rounded_progress_bar import RoundedProgressBar
from modules.dialog_theme import checkbox_theme_stylesheet
from modules.main_pages.base_page_styles import light_base_page_stylesheet, dark_base_page_stylesheet
from modules.ui_layout import apply_page_content_margins
from modules.ui_scale_manager import UiScaleManager

def size_text(value):
    """仅显示实际文件字节数；不把扫描估算当成已经释放空间。"""
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024

class SystemCleanupPage(QFrame):
    """扫描、分类勾选、确认清理、取消与真实结果；创建时不访问垃圾目录。"""
    def __init__(self, parent=None, *, scale_manager=None, light_theme=False, controller=None):
        super().__init__(parent)
        self.setObjectName("systemCleanupPage")
        self.scale_manager = scale_manager or UiScaleManager()
        self.light_theme = bool(light_theme)
        self.controller = controller or CleanupController(self)
        self.scanned = False
        self.mode = ""
        self.stats = {}
        self._updating = False
        self._preflight_intent = "scan"
        self._preflight_keys = []
        self._acknowledged_running = set()
        layout = QVBoxLayout(self)
        apply_page_content_margins(layout)
        heading = QLabel("系统清理", self)
        self.heading = heading
        layout.addWidget(heading)
        hint = QLabel("先扫描再清理。临时文件保留最近 7 天；运行中的软件缓存会跳过。保留设置、扩展和登录数据；勾选回收站后会永久清空。", self)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        tools = QHBoxLayout()
        self.scan_button = QPushButton("开始扫描", self)
        self.clean_button = QPushButton("清理所选", self)
        self.cancel_button = QPushButton("取消任务", self)
        self.custom_paths_button = QPushButton("自定义路径", self)
        for button in (self.scan_button, self.clean_button, self.custom_paths_button, self.cancel_button):
            button.setObjectName("downloadActionButton")
            button.setCursor(Qt.PointingHandCursor)
            tools.addWidget(button)
        self.clean_button.setProperty("cleanupAction", True)
        tools.addStretch()
        layout.addLayout(tools)
        self.table = CleanupTree(self)
        layout.addWidget(self.table, 1)
        self.summary = QLabel("尚未扫描", self)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.bar = RoundedProgressBar(self)
        self.bar.setObjectName("taskDialogProgressBar")
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        layout.addWidget(self.bar)
        self.status = QLabel("规则来源：Winapp2 · CC BY-SA 4.0；仅启用经审核的文件清理规则。", self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.custom_paths_button.clicked.connect(self.edit_custom_paths)
        self.scan_button.clicked.connect(self.start_scan)
        self.clean_button.clicked.connect(self.request_clean)
        self.cancel_button.clicked.connect(self.controller.cancel)
        self.table.itemChanged.connect(self._selection_changed)
        self.controller.progress.connect(self._progress)
        self.controller.finished.connect(self._finished)
        self.controller.activityChanged.connect(self._sync_buttons)
        self.set_light_theme(self.light_theme, force=True)
        self.apply_scale()
        self._sync_buttons()

    def selected_keys(self):
        return [key for key in self.table.checked_keys()
                if self.stats.get(key, {}).get("count", 0) or self.stats.get(key, {}).get("actionable", False)]

    def select_all(self, selected):
        if not self.controller.active:
            self.table.select_all(selected)

    def _selection_changed(self, item=None, column=0):
        if self._updating or column != 0:
            return
        self._sync_buttons()
        if self.scanned:
            items = [self.stats[key] for key in self.selected_keys()]
            self.summary.setText(f"已选 {len(items)} 项，{sum(i['count'] for i in items)} 个项目，扫描大小 {size_text(sum(i['size'] for i in items))}")
            if any(self.stats.get(key,{}).get("pending") for key in self.table.checked_keys()):
                self.status.setText("新勾选的项目尚未扫描，请点击开始扫描。")

    def _sync_buttons(self):
        active = self.controller.active
        self.scan_button.setEnabled(not active)
        self.clean_button.setEnabled(not active and self.scanned and bool(self.selected_keys()))
        self.cancel_button.setEnabled(active)
        self.custom_paths_button.setEnabled(not active)
        self.table.set_editable(not active)

    def edit_custom_paths(self):
        """仅编辑配置；保存后清空扫描清单，取消则保留原状。"""
        if self.controller.active:
            return
        from .custom_cleanup_paths_dialog import CustomCleanupPathsDialog
        dialog = None
        try:
            dialog = CustomCleanupPathsDialog(self.controller.paths_manager, self)
            if dialog.exec() != QDialog.Accepted:
                return
            self.controller.invalidate_scan()
            self.scanned = False
            self.stats = {}
            self._updating = True
            self.table.reset_stats("请重新扫描")
            enabled = any(item["enabled"] for item in dialog.saved_entries or [])
            self.table.items["custom_paths"].setCheckState(0,Qt.Checked if enabled else Qt.Unchecked)
            self._updating = False
            self.summary.setText("自定义路径已保存，尚未删除文件。")
            self.status.setText("请重新扫描后确认清理。")
            self._sync_buttons()
        except (OSError, ValueError) as exc:
            error = MessageDialog("自定义路径不可用", str(exc), self)
            error.exec()
            error.deleteLater()
        finally:
            if dialog is not None:
                dialog.deleteLater()

    def start_scan(self):
        """用户点击才扫描，后台读取规则并枚举路径，初次打开页面保持即用。"""
        if self.controller.active:
            return
        self._acknowledged_running = set()
        keys = self.table.checked_keys()
        if not keys:
            self.status.setText("请先勾选需要扫描的清理项目。")
            return
        self._start_preflight(keys, "scan")

    def _start_preflight(self, keys, intent):
        """扫描和清理共用进程预检；运行状态变化时必须重新判断。"""
        self.mode = "preflight"
        self._preflight_intent = intent
        self._preflight_keys = list(keys)
        self.status.setText("正在检查勾选的软件及其后台进程…")
        self.controller.preflight(keys)
        self._sync_buttons()

    def _begin_scan(self):
        """预检提示处理后才开始后台枚举；再次扫描会重新检查运行状态。"""
        self.mode = "scan"
        self.scanned = False
        self.stats = {}
        self.bar.setValue(0)
        self.status.setText("正在准备扫描…")
        self.summary.setText("扫描中…")
        self._updating = True
        self.table.reset_stats("未勾选，未扫描")
        for key in self.table.checked_keys():
            self.table.items[key].setText(3, "待扫描")
        self._updating = False
        self.controller.scan(self.table.checked_keys())
        self._sync_buttons()

    def request_clean(self):
        """点击清理时再次预检，避免扫描后软件重启却直接跳过。"""
        keys = self.selected_keys()
        if not self.controller.active and self.scanned and keys:
            self._start_preflight(keys, "clean")

    def _confirm_clean(self):
        """确认具体分类和扫描大小后才向服务提交清理任务。"""
        keys = self.selected_keys()
        if self.controller.active or not self.scanned or not keys:
            return
        specs = [s for s in SPECS if s.key in keys]
        count = sum(self.stats[key]["count"] for key in keys)
        size = sum(self.stats[key]["size"] for key in keys)
        text = ("清理项目：" + "、".join(s.title for s in specs) +
                f"\n扫描统计 {count} 个项目，共 {size_text(size)}（uv 为缓存总量，不代表可释放量）。\n文件将永久删除。占用、无权限或扫描后发生变化的文件会跳过。\n若选择回收站，将清空当前用户所有磁盘的回收站，无法再从回收站还原。\nuv 由自身工具清理未使用缓存；系统项由 Windows 接口执行，扫描大小为估算，不提供文件数量；取消会等待收尾。")
        if "custom_paths" in keys:
            roots = getattr(self.controller.engine, "custom_roots", ())
            text += "\n\n自定义清理目录（含子目录）：\n" + "\n".join(roots)
        if "winbox_packages" in keys:
            policy = self.controller.engine.file_policies.get("winbox_packages")
            text = "WinBox 安装包清理目录：" + str(policy.root) + "\n安装包与便携版压缩包删除后需重新下载。\n\n" + text
        warnings = [spec.title + "：" + spec.warning for spec in specs if spec.warning]
        if warnings:
            text = "聊天媒体删除提醒（不可恢复）\n\n" + "\n\n".join(warnings) + "\n\n" + text
        dialog = ConfirmDialog("确认永久删除聊天媒体" if warnings else "确认清理", text, self,
                               yes_text="我已了解，永久删除" if warnings else "开始清理")
        accepted = dialog.exec() == QDialog.Accepted
        dialog.deleteLater()
        if not accepted:
            return
        self.mode = "clean"
        self.scanned = False
        self.bar.setValue(0)
        self.status.setText("正在清理所选项目…")
        if not self.controller.clean(keys):
            self.status.setText("扫描清单已失效，请重新扫描。")
        self._sync_buttons()

    def _progress(self, value):
        self.bar.setRange(0, 1000 if value["total"] else 0)
        self.bar.setValue(min(1000, round(value["completed"]*1000/value["total"])) if value["total"] else 0)
        if value["stage"] == "scan":
            item = value["item"]
            self.stats[item["key"]] = item
            leaf = self.table.items[item["key"]]
            self._updating = True
            for column, text in ((1, "未扫描" if item.get("blocked") else "—" if item.get("count_unknown") else str(item["count"])),
                                 (2, "—" if item.get("blocked") or item.get("errors") and not item["size"] else size_text(item["size"])), (3,item["state"])):
                leaf.setText(column,text)
                leaf.setToolTip(column,item.get("detail") or item["state"])
            self._updating = False
            self.status.setText(f"扫描 {value['completed']}/{value['total']}：{value['title']}")
            if value.get("folder"):
                self.status.setText(self.status.text() + f" · 已检查 {value['checked']} 项\n{value['folder']}")
        else:
            result = value["result"]
            self.status.setText(f"正在清理：{value['title']} · 已处理 {result['processed']}/{result['total']}")
            self.summary.setText(f"已清理 {result['count']} 个项目，{size_text(result['size'])}；跳过 {result['skipped']} 个")

    def _finished(self, outcome):
        if self.mode == "preflight":
            self._sync_buttons()
            if not outcome.get("ok"):
                self.status.setText("检查未完成：" + outcome.get("error", "已取消"))
                return
            running = outcome["value"]
            if running:
                from modules.platform_services.cleanup_processes import FORCE_NAMES
                force_keys = self.controller.force_stop_keys
                text = "以下勾选项目的软件或后台进程仍在运行：\n" + "、".join(running)
                if force_keys:
                    text += ("\n窗口关闭不代表后台已退出。强制结束会关闭已确认的软件进程，未保存的内容、表单或下载可能丢失。"
                             "\n确认后关闭并重新扫描；清理仍需另行确认。")
                    if self.controller.npm_targets:
                        text += "\n关闭 npm 会中断正在执行的依赖安装，之后可能需要重新安装。"
                else:
                    text += "\n当前进程用途无法安全确认或暂不支持强制关闭，请手动退出后重新扫描；也可跳过这些项目继续。"
                closable = set(self.controller.running_names.intersection(FORCE_NAMES))
                closable.update(f"npm (node.exe, PID {p['pid']})" for p in self.controller.npm_targets)
                manual = self.controller.running_names.difference(FORCE_NAMES)
                if self.controller.npm_targets and not self.controller.npm_unknown:
                    manual.discard("node.exe")
                if closable:
                    text += "\n\n将强制关闭的进程：" + "、".join(sorted(closable))
                if manual:
                    text += "\n需自行退出的进程（仍会跳过）：" + "、".join(sorted(manual))
                dialog = ConfirmDialog("发现仍在运行的软件", text, self,
                                       yes_text="强制关闭并重新扫描" if force_keys else "继续并跳过",
                                       no_text="暂不操作")
                if force_keys:
                    skip = QPushButton("跳过并继续", dialog)
                    skip.setObjectName("settingsSecondaryButton")
                    skip.setMinimumHeight(self.scale_manager.px(32))
                    skip.clicked.connect(lambda: dialog.done(2))
                    dialog.button_layout.insertWidget(0, skip)
                choice = dialog.exec()
                dialog.deleteLater()
                if choice == QDialog.Accepted and force_keys:
                    self._acknowledged_running.update(self.controller.running_keys)
                    self.mode = "force_stop"
                    self.status.setText("正在结束已确认的软件；完成后重新扫描…")
                    if not self.controller.force_stop(force_keys):
                        self.status.setText("进程状态已变化，请重新扫描。")
                    self._sync_buttons()
                    return
                if choice not in (QDialog.Accepted, 2):
                    self.status.setText("已暂停，没有结束任何软件。")
                    return
                self._acknowledged_running.update(self.controller.running_keys)
            if self._preflight_intent == "clean":
                self._confirm_clean()
            else:
                self._begin_scan()
            return
        if self.mode == "force_stop":
            self._sync_buttons()
            if not outcome.get("ok"):
                self.status.setText("结束进程未完成：" + outcome.get("error", "已取消；部分进程可能已结束"))
                return
            result = outcome["value"]
            if result["remaining"] or result["failures"]:
                if result.get("diagnostics"):
                    import json
                    from modules.error_logs import record_message
                    record_message("关闭进程未完成：" + json.dumps(result["diagnostics"], ensure_ascii=False), source="system_cleanup")
                dialog = MessageDialog("部分软件未能结束",
                    "仍在运行：" + "、".join(result["remaining"]) + "\n" + "\n".join(result["failures"])
                    + "\n将重新扫描，仍被占用的项目会跳过。", self)
                dialog.exec()
                dialog.deleteLater()
                self._acknowledged_running.update(self._preflight_keys)
            self._begin_scan()
            return
        if self.mode == "scan":
            self.scanned = bool(outcome.get("ok"))
            if self.scanned:
                self.stats = outcome["value"]
                self._selection_changed()
                errors = sum(x["errors"] for x in self.stats.values())
                self.status.setText("扫描完成。" + (f" 有 {errors} 处路径未能读取，请查看状态提示。" if errors else "请选择需要清理的项目。"))
                checked = set(self.table.checked_keys())
                late = [key for key,item in self.stats.items() if item.get("blocked") and key in checked
                        and key not in self._acknowledged_running]
                if late:
                    self._start_preflight(late, "scan")
                    return
            else:
                self.summary.setText("扫描已取消，尚未删除文件。" if outcome.get("cancelled") else "扫描未完成，请重试。")
        else:
            self.scanned = False
            result = outcome.get("summary") or outcome.get("value") or {}
            self.summary.setText(f"实际清理 {result.get('count', 0)} 个项目，共 {size_text(result.get('size', 0))}；跳过 {result.get('skipped', 0)} 个。")
            self.status.setText(("清理已取消，已删除的文件不恢复。" if outcome.get("cancelled") else "清理完成。") + " 再次清理前请重新扫描。")
            if result.get("note"):
                self.summary.setToolTip(result["note"])
            if result.get("last_skip"):
                self.status.setToolTip("最后一项跳过原因：" + result["last_skip"])
            for item in self.table.items.values():
                item.setText(3,"请重新扫描")
        if outcome.get("error"):
            self.status.setText("任务未完成：" + outcome["error"])
            from modules.error_logs import record_message
            record_message(outcome["error"], source="system_cleanup")
        self._sync_buttons()

    def apply_scale(self):
        scale = self.scale_manager
        for button in (self.scan_button, self.clean_button, self.custom_paths_button, self.cancel_button):
            button.setMinimumHeight(scale.px(32))
        self.bar.setFixedHeight(scale.px(6))
        for i, width in enumerate((260, 100, 120, 200)):
            self.table.setColumnWidth(i, scale.px(width))
        self.set_light_theme(self.light_theme, force=True)

    def set_light_theme(self, light, force=False):
        if self.light_theme == bool(light) and not force:
            return
        self.light_theme = bool(light)
        qss = (light_base_page_stylesheet(":/icons/images/icons/cil-arrow-bottom.png", self.scale_manager)
               if light else dark_base_page_stylesheet(self.scale_manager))
        qss = qss.replace("#softwareDownloadPage", "#systemCleanupPage").replace("#softwareDownloadTable", "#systemCleanupTable")
        qss = qss.replace("QTableWidget#systemCleanupTable", "QTreeWidget#systemCleanupTable")
        qss += "\n" + checkbox_theme_stylesheet(light)
        if self.styleSheet() != qss:
            self.setStyleSheet(qss)
