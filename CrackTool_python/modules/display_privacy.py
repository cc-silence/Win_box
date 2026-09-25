"""Window-owned display privacy. Raw task data never changes."""
import re
from pathlib import PureWindowsPath
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLabel, QTextEdit, QLineEdit, QProgressBar
from modules.capture_services.privacy_mask import MASKED_TEXT


_MAC = re.compile(
    r"(?<![0-9a-f])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![0-9a-f])"
    r"|(?<![0-9a-f])[0-9a-f]{4}[.][0-9a-f]{4}[.][0-9a-f]{4}(?![0-9a-f])"
    r"|(?<![0-9a-z])[0-9a-f]{12}(?![0-9a-z])", re.IGNORECASE)


def controller_for(widget):
    while widget is not None:
        controller = getattr(widget, "display_privacy", None)
        if controller is not None:
            return controller
        widget = widget.parent() if hasattr(widget, "parent") else None
    return None


class DisplayPrivacy(QObject):
    changed = Signal()
    toggled = Signal(bool)
    MAX_IDENTITIES = 50000

    def __init__(self, service, parent):
        super().__init__(parent)
        self.enabled = False
        self._values = set()
        self._pattern = None
        self._dirty = False
        self._overflow = False
        self._snapshot_targets = None
        self.service = service
        service.snapshotChanged.connect(self._snapshot_changed)
        service.history.changed.connect(self._history_changed)
        service.importPrepared.connect(self._import_prepared)
        service.importIdentitiesReady.connect(self._import_identities_ready)
        self._snapshot_changed(service.snapshot)
        self._history_changed()

    def register_values(self, values):
        added = False
        for value in values:
            value = str(value or "")
            if not value or value == "__hidden__" or value in self._values:
                continue
            if len(self._values) >= self.MAX_IDENTITIES:
                self._overflow = True
                added = True
                break
            self._values.add(value)
            added = True
        if added:
            self._dirty = True
            if self.enabled:
                self.changed.emit()

    def register_targets(self, targets):
        values = []
        for target in targets:
            values.extend((target.ssid, target.bssid))
            values.extend(PureWindowsPath(value).name for value in (target.source, target.result_file) if value)
        self.register_values(values)

    def _snapshot_changed(self, snapshot):
        if snapshot.targets is not self._snapshot_targets:
            self._snapshot_targets = snapshot.targets
            self.register_targets(snapshot.targets)

    def _history_changed(self):
        self.register_targets(self.service.history.target(record) for record in self.service.history.records)

    def _import_identities_ready(self, identities):
        targets, skipped_names = identities
        self.register_targets(targets)
        self.register_values(skipped_names)

    def _import_prepared(self, prepared):
        entries, _groups, suggestions, _notes, _diagnostics, _settings = prepared
        self.register_values((*suggestions.values(), *(PureWindowsPath(path).name for path, _group in entries)))

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if self.enabled == enabled:
            return
        self.enabled = enabled
        self.toggled.emit(enabled)
        self.changed.emit()

    def text(self, value):
        text = str(value or "")
        if not self.enabled or not text:
            return text
        if self._overflow:
            return MASKED_TEXT
        if self._dirty:
            values = sorted(self._values, key=lambda value: (-len(value), value))
            self._pattern = re.compile("|".join(re.escape(value) for value in values)) if values else None
            self._dirty = False
        # Match once against original text, so replacements cannot be replaced again.
        spans = [match.span() for match in _MAC.finditer(text)]
        if self._pattern is not None:
            spans.extend(match.span() for match in self._pattern.finditer(text))
        if not spans:
            return text
        merged = []
        for start, end in sorted(spans):
            if merged and start < merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        parts, previous = [], 0
        for start, end in merged:
            parts.extend((text[previous:start], MASKED_TEXT))
            previous = end
        parts.append(text[previous:])
        return "".join(parts)


class PrivacyLabel(QLabel):
    """Retain raw label/tooltip in memory, expose only the display projection."""
    def __init__(self, *args, **kwargs):
        self._privacy = None
        self._raw_text = ""
        self._raw_tooltip = ""
        super().__init__(*args, **kwargs)
        self._raw_text = self.text()
        self._privacy = controller_for(self)
        if self._privacy is not None:
            self._privacy.changed.connect(self._refresh_privacy)
            self._refresh_privacy()

    def clear(self):
        self.setText("")

    def setText(self, text):
        self._raw_text = str(text)
        QLabel.setText(self, self._privacy.text(text) if self._privacy else str(text))

    def setToolTip(self, text):
        self._raw_tooltip = str(text)
        QLabel.setToolTip(self, self._privacy.text(text) if self._privacy else str(text))

    def _refresh_privacy(self):
        QLabel.setText(self, self._privacy.text(self._raw_text))
        QLabel.setToolTip(self, self._privacy.text(self._raw_tooltip))


class PrivacyTextEdit(QTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._raw_text = ""
        self._privacy = controller_for(self)
        if self._privacy is not None:
            self._privacy.changed.connect(self._refresh_privacy)

    def setPlainText(self, text):
        self._raw_text = str(text)
        QTextEdit.setPlainText(self, self._privacy.text(text) if self._privacy else str(text))

    def _refresh_privacy(self):
        scroll = self.verticalScrollBar().value()
        QTextEdit.setPlainText(self, self._privacy.text(self._raw_text))
        self.verticalScrollBar().setValue(scroll)


class PrivacyLineEdit(QLineEdit):
    """Editable values stay intact; sensitive inputs use Qt password echo."""
    def __init__(self, parent=None, *, sensitive=False):
        super().__init__(parent)
        self._privacy = controller_for(self)
        self._sensitive = sensitive
        self._raw_tooltip = ""
        self.textChanged.connect(self._refresh_privacy)
        if self._privacy is not None:
            self._privacy.changed.connect(self._refresh_privacy)
        self._refresh_privacy()

    def setToolTip(self, text):
        self._raw_tooltip = str(text)
        QLineEdit.setToolTip(self, self._privacy.text(text) if self._privacy else str(text))

    def _refresh_privacy(self, *_):
        hidden = bool(self._privacy and self._privacy.enabled and
                      (self._sensitive or self._privacy.text(self.text()) != self.text()))
        self.setEchoMode(QLineEdit.Password if hidden else QLineEdit.Normal)
        QLineEdit.setToolTip(self, self._privacy.text(self._raw_tooltip) if self._privacy else self._raw_tooltip)


class PrivacyProgressBar(QProgressBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._privacy = controller_for(self)
        self._raw_tooltip = ""
        if self._privacy is not None:
            self._privacy.changed.connect(self._refresh_privacy)

    def setToolTip(self, text):
        self._raw_tooltip = str(text)
        self._refresh_privacy()

    def _refresh_privacy(self):
        QProgressBar.setToolTip(self, self._privacy.text(self._raw_tooltip)
                               if self._privacy else self._raw_tooltip)
