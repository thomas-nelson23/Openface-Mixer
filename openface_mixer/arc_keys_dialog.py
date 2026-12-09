"""The ARC USB keys window: what each of the fifteen keys does.

On the left the ARC as it lies on the desk: its wheel with the fader it turns now, and its keys,
each showing what it does. Click a key there, or press it on the ARC, then choose what it does
on the right: a kind of action, then the action. A change applies at once (keys_changed); the
window that owns this one keeps the assignment for this computer.

Besides the fixed actions of arc.ACTION_GROUPS a key can point the wheel at any fader the
interface has (set_faders): an input's, a playback channel's or an output's.

Self-contained on purpose: the settings only need a button that opens it.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout,
)

from . import arc
from .theme import ACCENT, BG, HAIR, HAIR_STRONG, MUTED, SOFT, px

# the three big keys (Talkback, Speaker B, Dim) under the four columns: (column, span)
BIG_KEYS = ((0, 1), (1, 2), (3, 1))
# the kinds of fader the wheel can be pointed at: key prefix -> what the list calls them
FADER_KINDS = {"in": "Wheel: an input", "play": "Wheel: a playback channel",
               "out": "Wheel: an output"}
WHEEL_GROUP = "Wheel: monitors"     # the fader kinds are listed after this group


class ArcKeysDialog(QDialog):
    keys_changed = Signal(list)

    def __init__(self, keys, parent=None):
        super().__init__(parent)
        self.setWindowTitle("ARC USB keys")
        self.setObjectName("arcKeys")
        a, p = ACCENT.name(), px
        self.setStyleSheet(f"""
            QDialog#arcKeys {{ background:{BG.name()}; }}
            QFrame#arcUnit {{ background:rgba(4,12,18,0.62); border:1px solid {HAIR_STRONG};
                             border-radius:{p(14)}px; }}
            QLabel#arcWheel {{ border:2px solid {HAIR_STRONG}; border-radius:{p(32)}px;
                              color:{MUTED}; font-size:{p(9)}px; }}
            QLabel#arcWheelName {{ color:white; font-size:{p(13)}px; font-weight:600; }}
            QLabel#arcHead {{ color:white; font-size:{p(14)}px; font-weight:600; }}
            QLabel#arcSmall {{ color:{MUTED}; font-size:{p(10)}px; }}
            QPushButton#arcKey {{ border:1px solid {HAIR_STRONG}; border-radius:{p(8)}px;
                                 padding:{p(4)}px; color:{SOFT.name()}; font-size:{p(11)}px;
                                 background:rgba(255,255,255,0.03); }}
            QPushButton#arcKey:hover {{ border-color:rgba(42,212,255,0.5); color:white; }}
            QPushButton#arcKey:checked {{ border:2px solid {a}; color:white; font-weight:600;
                                         background:rgba(42,212,255,0.12); }}
            QListWidget {{ background:rgba(4,12,18,0.62); border:1px solid {HAIR};
                          border-radius:{p(8)}px; padding:{p(4)}px; outline:0;
                          font-size:{p(12)}px; color:{SOFT.name()}; }}
            QListWidget::item {{ padding:{p(5)}px {p(8)}px; border-radius:{p(5)}px; }}
            QListWidget::item:hover {{ background:rgba(42,212,255,0.08); color:white; }}
            QListWidget::item:selected {{ background:rgba(42,212,255,0.20); color:white; }}
        """)
        self.keys = list(keys)
        self.key = 0                    # the key being edited
        self.faders = []                # [(row title, [(fader key, name)])], see set_faders
        self.names = {}                 # {fader key: name}
        self._groups = []

        # ---- the ARC
        unit = QFrame()
        unit.setObjectName("arcUnit")
        u = QVBoxLayout(unit)
        u.setContentsMargins(px(14), px(14), px(14), px(14))
        u.setSpacing(px(12))
        top = QHBoxLayout()
        wheel = QLabel("WHEEL")
        wheel.setObjectName("arcWheel")
        wheel.setAlignment(Qt.AlignCenter)
        wheel.setFixedSize(px(64), px(64))
        top.addWidget(wheel)
        about = QVBoxLayout()
        about.setSpacing(px(2))
        small = QLabel("THE WHEEL TURNS")
        small.setObjectName("arcSmall")
        self.wheel_name = QLabel("Main Out")
        self.wheel_name.setObjectName("arcWheelName")
        tip = QLabel("A key can point it at any fader.")
        tip.setObjectName("arcSmall")
        about.addStretch(1)
        for w in (small, self.wheel_name, tip):
            about.addWidget(w)
        about.addStretch(1)
        top.addLayout(about, 1)
        u.addLayout(top)
        grid = QGridLayout()
        grid.setSpacing(px(8))
        self.buttons = []
        self.group = QButtonGroup(self)
        for r, row in enumerate(arc.KEY_ROWS):
            for col, k in enumerate(row):
                b = QPushButton()
                b.setObjectName("arcKey")
                b.setCheckable(True)
                b.setMinimumSize(px(112), px(52))
                b.clicked.connect(lambda _on, k=k: self.select(k))
                at, span = BIG_KEYS[col] if len(row) == 3 else (col, 1)
                grid.addWidget(b, r, at, 1, span)
                self.group.addButton(b, k)
                self.buttons.append(b)
        u.addLayout(grid)
        u.addStretch(1)

        # ---- what the picked key does
        pick = QVBoxLayout()
        pick.setSpacing(px(8))
        self.head = QLabel()
        self.head.setObjectName("arcHead")
        pick.addWidget(self.head)
        lists = QHBoxLayout()
        self.kinds = QListWidget()
        self.kinds.setFixedWidth(px(210))
        self.kinds.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.kinds.currentRowChanged.connect(self._show_kind)
        self.options = QListWidget()
        self.options.setMinimumWidth(px(220))
        self.options.itemClicked.connect(self._chosen)
        self.options.itemActivated.connect(self._chosen)
        self.options.currentItemChanged.connect(self._show_hint)
        lists.addWidget(self.kinds)
        lists.addWidget(self.options, 1)
        pick.addLayout(lists, 1)
        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        self.hint.setMinimumHeight(px(30))
        self.hint.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        pick.addWidget(self.hint)

        body = QHBoxLayout()
        body.setSpacing(px(16))
        body.addWidget(unit)
        body.addLayout(pick, 1)
        note = QLabel("Click a key, or press it on the ARC, then choose what it does. While this "
                      "window is open the ARC's keys only pick a key here. Changes apply at once "
                      "and are kept on this computer.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        buttons = QHBoxLayout()
        self.reset_btn = QPushButton("Reset all keys to default")
        self.reset_btn.setToolTip("The layout printed on the ARC USB")
        self.reset_btn.clicked.connect(self.reset)
        close = QPushButton("Done")
        close.clicked.connect(self.close)
        buttons.addWidget(self.reset_btn)
        buttons.addStretch(1)
        buttons.addWidget(close)
        lay = QVBoxLayout(self)
        lay.setSpacing(px(12))
        lay.addWidget(note)
        lay.addLayout(body, 1)
        lay.addLayout(buttons)
        self.set_keys(self.keys)

    # ------------------------------------------------------------------ from the owner
    def set_faders(self, faders):
        """faders: [(row title, [(fader key, name)])], the faders this interface shows."""
        self.faders = faders
        self.names = {key: name for _title, row in faders for key, name in row}
        self.set_keys(self.keys)

    def set_wheel(self, name):
        """The name of the fader the wheel turns now."""
        self.wheel_name.setText(name)

    def set_keys(self, keys):
        self.keys = list(keys)
        for k, b in enumerate(self.buttons):
            b.setText(f"{arc.KEY_NAMES[k].upper()}\n{arc.action_name(self.keys[k], self.names)}")
            b.setToolTip(arc.hint(self.keys[k]))
        self.select(self.key)

    def reset(self):
        self.set_keys(arc.DEFAULT_KEYS)
        self.keys_changed.emit(list(self.keys))

    def select(self, k):
        """Edit key k: it is the one lit on the left, and the lists show what it does."""
        self.key = k
        self.buttons[k].setChecked(True)
        self.head.setText(f"{arc.KEY_NAMES[k]} key")
        action = self.keys[k]
        self._groups = self._action_groups(action)
        self.kinds.blockSignals(True)
        self.kinds.clear()
        self.kinds.addItems([heading for heading, _group in self._groups])
        row = next(i for i, (_h, group) in enumerate(self._groups)
                   if any(a == action for a, _n in group))
        self.kinds.setCurrentRow(row)
        self.kinds.blockSignals(False)
        self._show_kind(row)

    # ------------------------------------------------------------------ the lists
    def _action_groups(self, action):
        """arc.ACTION_GROUPS with the faders the wheel can turn after the monitors. A fader
        the key has that this interface does not show is listed too, so that it stays chosen."""
        groups = []
        fader = arc.wheel_fader(action)
        for heading, group in arc.ACTION_GROUPS:
            groups.append((heading, list(group)))
            if heading != WHEEL_GROUP:
                continue
            for kind, title in FADER_KINDS.items():
                rows = [(arc.WHEEL + key, name) for _t, row in self.faders for key, name in row
                        if key.startswith(kind + ":")]
                if fader and fader.startswith(kind + ":") and fader not in self.names:
                    rows.append((action, arc.action_name(action)[len("Wheel: "):]
                                 + " (not shown on this interface)"))
                if rows:
                    groups.append((title, rows))
        return groups

    def _show_kind(self, row):
        if not 0 <= row < len(self._groups):
            return
        self.options.blockSignals(True)
        self.options.clear()
        for action, name in self._groups[row][1]:
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, action)
            self.options.addItem(item)
            if action == self.keys[self.key]:
                item.setText(f"✓  {name}")
                self.options.setCurrentItem(item)
        self.options.blockSignals(False)
        self._show_hint(self.options.currentItem())

    def _show_hint(self, item, _previous=None):
        self.hint.setText(arc.hint(item.data(Qt.UserRole)) if item else
                          "Choose what the key does from the list.")

    def _chosen(self, item):
        if item.data(Qt.UserRole) != self.keys[self.key]:
            self.assign(self.key, item.data(Qt.UserRole))

    def assign(self, k, action):
        """Key k does action, as when chosen from the lists."""
        self.key = k
        self.keys[k] = action
        self.set_keys(self.keys)
        self.keys_changed.emit(list(self.keys))

    def shown_options(self):
        """The actions the options list shows now."""
        return [self.options.item(i).data(Qt.UserRole) for i in range(self.options.count())]
