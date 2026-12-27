"""The ? on each tab and the help that opens when the mouse is over it."""
from __future__ import annotations

from PyQt6.QtCore import QEvent, QPoint, QSize, Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QApplication, QFrame, QTextBrowser, QToolButton, QVBoxLayout

OPEN_DELAY, CLOSE_DELAY = 200, 300
SIZE = QSize(640, 560)


class HelpPopup(QFrame):
    """Stays open while the mouse is over it or over its ?, so that it can be scrolled."""

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.ToolTip)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFrameShape(QFrame.Shape.Box)
        self.button: HelpButton | None = None
        self.view = QTextBrowser()
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.addWidget(self.view)
        self.closing = QTimer(self, singleShot=True, interval=CLOSE_DELAY)
        self.closing.timeout.connect(self._close_if_left)

    def open(self, button: HelpButton) -> None:
        self.closing.stop()
        if self.isVisible() and self.button is button:
            return
        self.button = button
        self.view.setHtml(button.text_source())
        area = button.screen().availableGeometry()
        size = SIZE.boundedTo(area.size())
        corner = button.mapToGlobal(QPoint(0, button.height() + 4))
        self.setGeometry(max(area.left(), min(corner.x(), area.right() - size.width())),
                         max(area.top(), min(corner.y(), area.bottom() - size.height())),
                         size.width(), size.height())
        self.show()

    def _close_if_left(self) -> None:
        mouse = QCursor.pos()
        over_button = (self.button and self.button.isVisible()
                       and self.button.rect().contains(self.button.mapFromGlobal(mouse)))
        if not over_button and not self.geometry().contains(mouse):
            self.hide()

    def enterEvent(self, event):
        self.closing.stop()

    def leaveEvent(self, event):
        self.closing.start()

    def showEvent(self, event):
        QApplication.instance().installEventFilter(self)

    def hideEvent(self, event):
        QApplication.instance().removeEventFilter(self)

    def eventFilter(self, obj, event):
        """Esc, a click elsewhere or switching to another program closes the help."""
        kind = event.type()
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.hide()
            return True
        if kind == QEvent.Type.ApplicationDeactivate:
            self.hide()
        elif kind == QEvent.Type.MouseButtonPress and obj.isWidgetType():
            if obj is not self.button and obj is not self and not self.isAncestorOf(obj):
                self.hide()
        return False


class HelpButton(QToolButton):
    def __init__(self, popup: HelpPopup, text_source, parent=None):
        super().__init__(parent)
        self.popup, self.text_source = popup, text_source
        self.setText("?")
        self.setAccessibleName("Help")
        self.setFixedSize(16, 16)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setStyleSheet("QToolButton { border: 1px solid gray; border-radius: 8px; font-weight: bold; "
                           "font-size: 11px; padding: 0 } QToolButton:hover { background: "
                           "palette(highlight); color: palette(highlighted-text) }")
        self.opening = QTimer(self, singleShot=True, interval=OPEN_DELAY)
        self.opening.timeout.connect(lambda: popup.open(self))
        self.clicked.connect(lambda: popup.open(self))

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.popup.button is self:
            self.popup.closing.stop()
        self.opening.start()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.opening.stop()
        self.popup.closing.start()

    def wheelEvent(self, event):
        if self.popup.isVisible():      # scroll the help instead of switching tabs
            bar = self.popup.view.verticalScrollBar()
            bar.setValue(bar.value() - event.angleDelta().y())
        event.accept()
