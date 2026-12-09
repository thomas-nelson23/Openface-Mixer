"""The ARC USB keys window: what each of the fifteen keys does, laid out as they sit on the unit.

Any key can do any action in arc.ACTION_GROUPS. A change applies at once (keys_changed); the
window that owns this one keeps the assignment for this computer. Pressing a key on the ARC
while this window is open shows which one it is (show_pressed).

Self-contained on purpose: the settings only need a button that opens it.
"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from . import arc
from .theme import ACCENT, BG, HAIR_STRONG, key_label, px

FLASH_MS = 1500             # how long a pressed key stays outlined
# the three big keys (Talkback, Speaker B, Dim) under the four columns: (column, span)
BIG_KEYS = ((0, 1), (1, 2), (3, 1))


class KeyBox(QComboBox):
    """A key's action, in the groups of arc.ACTION_GROUPS. The wheel never changes one."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMaxVisibleItems(24)
        for heading, group in arc.ACTION_GROUPS:
            if self.count():
                self.insertSeparator(self.count())
            if heading:
                self.addItem(heading.upper())
                self.model().item(self.count() - 1).setEnabled(False)
            for action, name in group:
                self.addItem(name, action)

    def set_action(self, action):
        self.setCurrentIndex(self.findData(action))

    def wheelEvent(self, e):
        e.ignore()


class ArcKeysDialog(QDialog):
    keys_changed = Signal(list)

    def __init__(self, keys, parent=None):
        super().__init__(parent)
        self.setWindowTitle("ARC USB keys")
        self.setObjectName("arcKeys")
        self.setStyleSheet(
            f"QDialog#arcKeys {{ background:{BG.name()}; }}"
            f"QFrame#arcKey {{ border:1px solid {HAIR_STRONG}; border-radius:{px(8)}px; }}"
            f"QFrame#arcKey[pressed=\"true\"] {{ border:2px solid {ACCENT.name()}; }}")
        self.keys = list(keys)
        lay = QVBoxLayout(self)
        hint = QLabel("Choose what each key does. Press a key on the ARC to find it here. "
                      "Changes apply at once and are kept on this computer.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        grid = QGridLayout()
        grid.setSpacing(px(8))
        self.cells, self.boxes = [], []
        for r, row in enumerate(arc.KEY_ROWS):
            for col, k in enumerate(row):
                cell = QFrame()
                cell.setObjectName("arcKey")
                v = QVBoxLayout(cell)
                v.setContentsMargins(px(8), px(6), px(8), px(8))
                v.addWidget(key_label(arc.KEY_NAMES[k]))
                box = KeyBox()
                box.setMinimumWidth(px(170))
                box.activated.connect(lambda _i, k=k: self._assign(k))
                v.addWidget(box)
                # the three big keys are spread under the four columns
                at, span = BIG_KEYS[col] if len(row) == 3 else (col, 1)
                grid.addWidget(cell, r, at, 1, span)
                self.cells.append(cell)
                self.boxes.append(box)
        lay.addLayout(grid)
        buttons = QHBoxLayout()
        self.reset_btn = QPushButton("Reset to default")
        self.reset_btn.setToolTip("The layout printed on the ARC USB")
        self.reset_btn.clicked.connect(self.reset)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        buttons.addWidget(self.reset_btn)
        buttons.addStretch(1)
        buttons.addWidget(close)
        lay.addLayout(buttons)
        self._flash = QTimer(self, singleShot=True, interval=FLASH_MS)
        self._flash.timeout.connect(lambda: self._outline(None))
        self.set_keys(self.keys)

    def set_keys(self, keys):
        self.keys = list(keys)
        for box, action in zip(self.boxes, self.keys):
            box.set_action(action)

    def reset(self):
        self.set_keys(arc.DEFAULT_KEYS)
        self.keys_changed.emit(list(self.keys))

    def _assign(self, k):
        action = self.boxes[k].currentData()
        if action is None:              # a heading: can't be chosen, but be safe
            self.boxes[k].set_action(self.keys[k])
            return
        self.keys[k] = action
        self.keys_changed.emit(list(self.keys))

    def show_pressed(self, k):
        """Key k was pressed on the ARC: outline it for a moment and put the focus on its list."""
        self._outline(k)
        self.boxes[k].setFocus(Qt.OtherFocusReason)
        self._flash.start()

    def hideEvent(self, e):
        self._flash.stop()
        self._outline(None)
        super().hideEvent(e)

    def pressed_key(self):
        """The key outlined now, or None."""
        return next((k for k, c in enumerate(self.cells) if c.property("pressed")), None)

    def _outline(self, k):
        for i, cell in enumerate(self.cells):
            if bool(cell.property("pressed")) != (i == k):
                cell.setProperty("pressed", i == k)
                cell.style().unpolish(cell)
                cell.style().polish(cell)
