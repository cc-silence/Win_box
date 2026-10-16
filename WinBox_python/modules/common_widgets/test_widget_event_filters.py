"""Widget-scoped filters retain native interactions and release destroyed owners."""
import unittest
import weakref
import gc
from PySide6.QtCore import QObject, QEvent, Qt, QPointF, QPoint, QMimeData, QUrl
from PySide6.QtGui import QWheelEvent, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QWidget, QLineEdit, QSpinBox
from modules.common_widgets.widget_event_filters import install_widget_event_filter
from modules.interaction_guards import install_interaction_guards
from modules.common_widgets.path_drop import install_path_drop_support, PATH_DROP_PROPERTY
from modules.common_widgets.input_appearance import install_input_appearance
from modules.common_widgets.tooltip_policy import install_tooltip_policy

class Recorder(QObject):
    def __init__(self):
        super().__init__(); self.received = []
    def eventFilter(self, watched, event):
        if event.type() == QEvent.User: self.received.append(watched)
        return False

class WidgetFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        install_interaction_guards(cls.app)
        install_path_drop_support(cls.app)
        install_input_appearance(cls.app)
        install_tooltip_policy(cls.app)

    def test_existing_and_new_widgets_exclude_internal_qobjects(self):
        existing = QWidget(); existing.ensurePolished()
        recorder = Recorder()
        install_widget_event_filter(self.app, recorder, lambda widget: True)
        new = QWidget(); new.ensurePolished()
        internal = QObject()
        for target in (existing, new, internal): self.app.sendEvent(target, QEvent(QEvent.User))
        self.assertEqual(recorder.received, [existing, new])
        existing.deleteLater(); new.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_new_spinbox_wheel_and_line_edit_drop(self):
        spin = QSpinBox(); spin.setValue(5); spin.ensurePolished()
        wheel = QWheelEvent(QPointF(1,1), QPointF(1,1), QPoint(), QPoint(0,120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(spin, wheel)
        self.assertEqual(spin.value(), 5)
        line = QLineEdit(); line.setProperty(PATH_DROP_PROPERTY, True); line.setAcceptDrops(True); line.ensurePolished()
        mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile('C:/example.txt')])
        self.app.sendEvent(line, QDragEnterEvent(QPoint(1,1), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.app.sendEvent(line, QDropEvent(QPointF(1,1), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(line.text(), 'C:\\example.txt')
        spin.deleteLater(); line.deleteLater(); self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_registration_does_not_hold_owner_alive(self):
        recorder = Recorder(); reference = weakref.ref(recorder)
        install_widget_event_filter(self.app, recorder, lambda widget: True)
        del recorder; gc.collect()
        self.assertIsNone(reference())
        widget = QWidget(); widget.ensurePolished(); widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

if __name__ == '__main__': unittest.main()
