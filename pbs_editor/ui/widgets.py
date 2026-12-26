"""Field editors. Each has set_value(str or None), set_hint(text) and an edited signal."""
from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, QRegularExpression, QStringListModel, Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QRegularExpressionValidator
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDialog,
                             QDialogButtonBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox,
                             QStyledItemDelegate, QTableWidget, QTableWidgetItem, QToolButton,
                             QVBoxLayout, QWidget)

from ..references import scan_value
from ..schema import (BOOL, CHOICE, COMMAND_FIELDS, COMMANDS, FLAGS, GRID, LIST, LONGTEXT, TUPLE,
                      Field, parse_bool, split_flags, split_values)

NUMBER_PATTERNS = {"i": "-?[0-9]*", "u": "[0-9]*", "v": "[0-9]*", "f": r"-?[0-9]*\.?[0-9]*"}
_NOT_CLOSED = ("map", "functions")


class InputFilter(QObject):
    """Sends Ctrl+Z/Y to the app's history and stops the wheel changing dropdowns."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.ShortcutOverride and (
                event.matches(QKeySequence.StandardKey.Undo)
                or event.matches(QKeySequence.StandardKey.Redo)):
            event.ignore()
            return True
        if (event.type() == QEvent.Type.Wheel and isinstance(obj, QComboBox)
                and not obj.hasFocus()):
            event.ignore()
            return True
        return False


_filter = None


def install_filter(*widgets) -> None:
    global _filter
    _filter = _filter or InputFilter()
    for w in widgets:
        w.installEventFilter(_filter)


def restrict(edit: QLineEdit, code: str, separators: str = "") -> None:
    pattern = NUMBER_PATTERNS.get(code.lower(), f"[^#{separators}]*")
    edit.setValidator(QRegularExpressionValidator(QRegularExpression(pattern), edit))


def allows_new(ref: str | None) -> bool:
    """Whether values that aren't in the dropdown may be typed."""
    return ref in _NOT_CLOSED or (ref or "").startswith("file:")


class ChoiceCombo(QComboBox):
    """Dropdown whose first entry means 'not in file'. Unknown values are kept."""
    edited = pyqtSignal(object, bool)

    def __init__(self, searchable=False, allow_new=False, parent=None):
        super().__init__(parent)
        self.allow_new = allow_new
        self._value: str | None = None
        self._options: dict[str, str] | None = None
        self._base_count = 0
        self.setMaxVisibleItems(20)
        self.setMinimumContentsLength(8)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        install_filter(self)
        if searchable:
            self.setEditable(True)
            self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            completer = self.completer()
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            self.lineEdit().editingFinished.connect(self._typed)
            install_filter(self.lineEdit())
        self.activated.connect(lambda i: self._choose(self.itemData(i)))
        self.set_options({})

    def set_options(self, options: dict[str, str]) -> None:
        if options == self._options:
            return
        self._options = options
        self.blockSignals(True)
        self.clear()
        self.addItem("(not set)", None)
        for key, name in options.items():
            self.addItem(f"{key} - {name}" if name and name != key else key, key)
        self._base_count = self.count()
        self.blockSignals(False)
        self.set_value(self._value)

    def set_hint(self, hint: str) -> None:
        self.setItemText(0, f"({hint})")
        if self.isEditable():
            self.lineEdit().setPlaceholderText(f"({hint})")

    def set_value(self, value: str | None) -> None:
        self.blockSignals(True)
        self._value = value or None
        while self.count() > self._base_count:
            self.removeItem(self.count() - 1)
        index = 0
        if self._value:
            index = self.findData(self._value)
            if index < 0:
                self.addItem(self._value, self._value)
                index = self.count() - 1
        self.setCurrentIndex(index)
        if self.isEditable():
            self.setEditText(self.itemText(index) if index else "")
            self.lineEdit().setCursorPosition(0)
        self.blockSignals(False)

    def value(self) -> str | None:
        return self._value

    def _choose(self, value) -> None:
        changed = value != self._value
        self.set_value(value)
        if changed:
            self.edited.emit(value, False)

    def resolve(self, text: str) -> tuple[bool, str | None]:
        """Typed text -> (understood, value), matching label, ID or name."""
        text = text.strip()
        if not text:
            return True, None
        low = text.lower()
        for test in (lambda label, key: low in (label.lower(), key.lower()),
                     lambda label, key: label.lower() == f"{key} - {text}".lower()):
            for i in range(1, self.count()):
                if test(self.itemText(i), self.itemData(i)):
                    return True, self.itemData(i)
        if self.allow_new or self._base_count <= 1:
            return True, text.replace("#", "")
        return False, None

    def _typed(self) -> None:
        ok, value = self.resolve(self.currentText())
        self._choose(value if ok else self._value)

    def commit(self) -> None:
        if self.isEditable() and self.lineEdit().isModified():
            self._typed()


class TextEdit(QLineEdit):
    edited = pyqtSignal(object, bool)

    def __init__(self, code="s", parent=None):
        super().__init__(parent)
        restrict(self, code)
        install_filter(self)
        self.textEdited.connect(lambda t: self.edited.emit(t.strip() or None, True))

    def set_value(self, value):
        if self.text().strip() != (value or ""):
            self.setText(value or "")
            self.setCursorPosition(0)

    def set_hint(self, hint):
        self.setPlaceholderText(hint)


class LongEdit(QPlainTextEdit):
    edited = pyqtSignal(object, bool)
    rejected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTabChangesFocus(True)
        self.setFixedHeight(82)
        self._loading = False
        install_filter(self)
        self.textChanged.connect(self._changed)

    def set_value(self, value):
        if self.toPlainText().strip() != (value or ""):
            self._loading = True
            self.setPlainText(value or "")
            self._loading = False

    def set_hint(self, hint):
        self.setPlaceholderText(hint)

    def _changed(self):
        if self._loading:
            return
        text = self.toPlainText()
        clean = text.replace("\r", "").replace("\n", " ").replace("#", "")
        if clean != text:       # it's one line in the file, and "#" starts a comment
            pos = self.textCursor().position() - (len(text) - len(clean))
            self._loading = True
            self.setPlainText(clean)
            self._loading = False
            cursor = self.textCursor()
            cursor.setPosition(max(0, min(pos, len(clean))))
            self.setTextCursor(cursor)
            if "#" in text:
                self.rejected.emit("'#' starts a comment in PBS files, so it was left out.")
        self.edited.emit(clean.strip() or None, True)


class BoolEdit(QCheckBox):
    """Third state = not in the file."""
    edited = pyqtSignal(object, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTristate(True)
        self._hint = ""
        self.checkStateChanged.connect(self._changed)

    def set_value(self, value):
        self.blockSignals(True)
        b = parse_bool(value)
        self.setCheckState(Qt.CheckState.PartiallyChecked if b is None
                           else Qt.CheckState.Checked if b else Qt.CheckState.Unchecked)
        self.setText(value or self._hint)
        self.blockSignals(False)

    def set_hint(self, hint):
        self._hint = hint

    def _changed(self, state):
        value = (None if state == Qt.CheckState.PartiallyChecked
                 else "true" if state == Qt.CheckState.Checked else "false")
        self.edited.emit(value, False)


def _part_editor(field: Field, part: int, refs):
    ref = field.ref(part)
    if ref:
        w = ChoiceCombo(searchable=not ref.startswith("="), allow_new=allows_new(ref))
        w.set_options(refs.options(ref))
        return w
    return TextEdit(field.parts[part])


class TupleEdit(QWidget):
    """Fixed number of values, e.g. BaseStats: one small box for each."""
    edited = pyqtSignal(object, bool)

    def __init__(self, field: Field, refs, parent=None):
        super().__init__(parent)
        self.field, self._value = field, None
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(1)
        self.editors, self.captions = [], []
        per_row = 3 if len(field.parts) > 4 else len(field.parts)
        for i in range(len(field.parts)):
            w = _part_editor(field, i, refs)
            w.edited.connect(self._changed)
            label = QLabel(field.label(i))
            label.setStyleSheet("color: gray; font-size: 8pt")
            row, column = divmod(i, per_row)
            grid.addWidget(label, row * 2, column)
            grid.addWidget(w, row * 2 + 1, column)
            wide = field.ref(i) or field.parts[i] in "sq"
            grid.setColumnStretch(column, max(grid.columnStretch(column), 3 if wide else 1))
            self.editors.append(w)
            self.captions.append(label)

    def set_options(self, refs):
        for i, w in enumerate(self.editors):
            if isinstance(w, ChoiceCombo):
                w.set_options(refs.options(self.field.ref(i)))

    def set_value(self, value):
        if value == self._value and value is not None:
            return
        self._value = value
        parts = split_values(value)
        for i, w in enumerate(self.editors):
            w.set_value(parts[i] if i < len(parts) else None)
            if self.field.shown and i >= self.field.shown:
                for x in (w, self.captions[i]):
                    x.setVisible(len(parts) > self.field.shown)

    def set_hint(self, hint):
        self.setToolTip(f"{self.field.tip}\n{hint}".strip())

    def _changed(self, _value, typing):
        parts = [(w.value() if isinstance(w, ChoiceCombo) else w.text().strip()) or ""
                 for w in self.editors]
        for i, code in enumerate(self.field.parts):     # text with a comma needs quotes
            if code in "sS" and "," in parts[i] and '"' not in parts[i]:
                parts[i] = f'"{parts[i]}"'
        while parts and not parts[-1]:
            parts.pop()
        self._value = ",".join(parts) or None
        self.edited.emit(self._value, typing)

    def commit(self):
        for w in self.editors:
            if isinstance(w, ChoiceCombo):
                w.commit()


class ListEdit(QWidget):
    """Comma-separated IDs: type with suggestions, or use the Choose dialog."""
    edited = pyqtSignal(object, bool)

    def __init__(self, field: Field, refs, kind: str, parent=None):
        super().__init__(parent)
        self.field, self.refs, self.kind = field, refs, kind
        self.edit = TextEdit()
        self.edit.edited.connect(self.edited)
        self.edit.textEdited.connect(self._suggest)
        self.model = QStringListModel(self)
        self.completer = QCompleter(self.model, self)
        self.completer.setWidget(self.edit)
        self.completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.activated.connect(self._complete)
        button = QToolButton(text="Choose...")
        button.clicked.connect(self.choose)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.edit, 1)
        box.addWidget(button)
        self.setFocusProxy(self.edit)

    def _choices(self) -> dict[str, str]:
        if self.field.kind == FLAGS:
            return {f: "" for f in self.refs.flags(self.kind)}
        return self.refs.options(self.field.ref(0))

    def set_options(self, refs):
        self.refs = refs

    def set_value(self, value):
        self.edit.set_value(value)
        self.edit.setToolTip((value or "").replace(",", ", ") if len(value or "") > 40
                             else self.field.tip)

    def set_hint(self, hint):
        self.edit.setPlaceholderText(hint)

    def _word(self):
        text, pos = self.edit.text(), self.edit.cursorPosition()
        start = text.rfind(",", 0, pos) + 1
        end = text.find(",", pos)
        return start, len(text) if end < 0 else end

    def _suggest(self, text):
        start, end = self._word()
        word = text[start:end].strip()
        choices = self._choices()
        if len(word) < 2 or word in choices:
            self.completer.popup().hide()
            return
        self.model.setStringList(list(choices))
        self.completer.setCompletionPrefix(word)
        self.completer.complete()

    def _complete(self, choice):
        start, end = self._word()
        text = self.edit.text()
        self.edit.setText(text[:start] + choice + text[end:])
        self.edit.setCursorPosition(start + len(choice))
        self.edited.emit(self.edit.text(), False)

    def choose(self):
        dialog = choose_dialog(self.field, self.edit.text(), self.refs, self.kind, self)
        if dialog.exec():
            self.set_value(dialog.value())
            self.edited.emit(dialog.value(), False)


def choose_dialog(field, value, refs, kind, parent=None) -> QDialog:
    if field.kind == FLAGS:
        types = refs.entries("types") if kind == "items" else {}
        return FlagsDialog(value, refs.flags(kind), types, kind == "items", parent)
    return ListDialog(field.name, value, refs.options(field.ref(0)), parent)


# ---- grids for values made of rows --------------------------------------------
class _GridDelegate(QStyledItemDelegate):
    def __init__(self, grid):
        super().__init__(grid)
        self.grid = grid

    def createEditor(self, parent, option, index):
        ref, code = self.grid.cell_type(index.row(), index.column())
        if ref:
            combo = ChoiceCombo(searchable=not ref.startswith("="), allow_new=allows_new(ref),
                                parent=parent)
            combo.set_options(self.grid.refs.options(ref) if ref != "commands"
                              else {c: "" for c in COMMAND_FIELDS})
            combo.edited.connect(lambda *_: self.commitData.emit(combo))
            return combo
        edit = QLineEdit(parent)
        restrict(edit, code, "" if self.grid.free_text else ",")
        return edit

    def setEditorData(self, editor, index):
        text = index.data(Qt.ItemDataRole.EditRole) or ""
        editor.set_value(text) if isinstance(editor, ChoiceCombo) else editor.setText(text)

    def setModelData(self, editor, model, index):
        if isinstance(editor, ChoiceCombo):
            editor.blockSignals(True)
            editor.commit()
            editor.blockSignals(False)
            model.setData(index, editor.value() or "")
        else:
            model.setData(index, editor.text().strip())


class GridEdit(QWidget):
    """Rows of values: level-up moves, evolutions, encounter slots, particle commands..."""
    edited = pyqtSignal(object, bool)

    def __init__(self, field: Field, refs, parent=None):
        super().__init__(parent)
        self.field, self.refs, self._value, self._loading = field, refs, None, False
        self.commands = field.kind == COMMANDS
        # One free text per row (phone messages, Dex lines)
        self.free_text = self.commands or len(field.parts) == 1
        self._rows: list[str] = []      # the text of each row, exactly as in the file
        columns = 2 if self.commands else len(field.parts)
        self.table = QTableWidget(0, columns)
        self.table.setHorizontalHeaderLabels([field.label(i) for i in range(columns)])
        self.table.setItemDelegate(_GridDelegate(self))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for i, code in enumerate(field.parts if not self.commands else ""):
            if code.lower() in "iuvf" and not field.ref(i):
                header.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
                header.resizeSection(i, 75)
        self.table.cellChanged.connect(self._cell_changed)
        buttons = QVBoxLayout()
        buttons.setSpacing(1)
        for text, tip, slot in (("+", "Add a row (copies the selected one)", self.add_row),
                                ("\u2212", "Remove the selected rows", self.remove_rows),
                                ("\u2191", "Move up", lambda: self.move_row(-1)),
                                ("\u2193", "Move down", lambda: self.move_row(1))):
            b = QToolButton(text=text, toolTip=tip)
            b.setFixedWidth(24)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            buttons.addWidget(b)
        buttons.addStretch(1)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.table, 1)
        box.addLayout(buttons)
        self._resize()

    def set_options(self, refs):
        self.refs = refs

    def set_hint(self, hint):
        self.table.setToolTip(self.field.tip)

    def cell_type(self, row, column) -> tuple[str | None, str]:
        """(where the choices come from, schema code) for one cell."""
        if self.commands:
            return ("commands", "s") if column == 0 else (None, "q")
        if self.free_text and self.field.repeat:
            return None, "q"            # a line that is itself a list
        ref = self.field.ref(column)
        if ref != "evo":
            return ref, self.field.parts[column]
        parts, _ = scan_value(self.field, self._rows[row], self.refs.game)
        probe, _ = scan_value(self.field, ",".join([*(split_values(self._rows[row]) + ["", ""])[:2], "1"]),
                              self.refs.game)
        return probe[-1].ref, probe[-1].code

    # ---- value <-> rows ----
    def _split(self, value: str | None) -> list[str]:
        if not value:
            return []
        if self.field.multi:
            return value.split("\n")
        parts, n = split_values(value), len(self.field.parts)
        return [",".join(parts[i:i + n]) for i in range(0, len(parts), n)]

    def _cells(self, row: str) -> list[str]:
        if self.commands:
            name, _, rest = row.partition("=")
            return [name.strip(), rest.strip()]
        if self.free_text:
            return [row]
        parts = split_values(row)
        return (parts + [""] * len(self.field.parts))[:len(self.field.parts)]

    def _join(self, cells: list[str]) -> str:
        if self.commands:
            return f"{cells[0]} = {cells[1]}"
        cells = list(cells)
        while len(cells) > 1 and not cells[-1]:
            cells.pop()
        return ",".join(cells)

    def value(self) -> str | None:
        return ("\n" if self.field.multi else ",").join(self._rows) or None

    def set_value(self, value):
        if value == self._value:
            return
        self._value = value
        self._rows = self._split(value)
        self._show()

    def _show(self, current: int | None = None):
        self._loading = True
        self.table.setRowCount(len(self._rows))
        for r, row in enumerate(self._rows):
            for c, text in enumerate(self._cells(row)):
                item = self.table.item(r, c)
                if item is None:
                    self.table.setItem(r, c, item := QTableWidgetItem())
                item.setText(text)
                ref = None if self.commands else self.field.ref(c)
                item.setToolTip(self.refs.options(ref).get(text, "") if ref else text)
        self._loading = False
        self._resize()
        if current is not None and self._rows:
            self.table.setCurrentCell(max(0, min(current, len(self._rows) - 1)), 0)

    def _resize(self):
        rows = min(max(self.table.rowCount(), 1), 9)
        self.table.setFixedHeight(max(rows * 22 + 30, 96))

    def _emit(self):
        self._value = self.value()
        self.edited.emit(self._value, False)

    def _cell_changed(self, r, c):
        if self._loading:
            return
        cells = [self.table.item(r, i).text() if self.table.item(r, i) else ""
                 for i in range(self.table.columnCount())]
        if self._cells(self._rows[r]) != cells:
            self._rows[r] = self._join(cells)
            self._emit()

    # ---- buttons ----
    def _default_row(self) -> str:
        if self.commands:
            return "SetX = 0,0"
        cells = []
        for i, code in enumerate(self.field.parts):
            options = self.refs.options(self.field.ref(i))
            cells.append(next(iter(options), "") if options and code.islower()
                         else {"b": "true"}.get(code, "1" if code in "iuvf" else
                                                "" if code.isupper() else "text"))
        return self._join(cells)

    def add_row(self):
        r = self.table.currentRow()
        r = r if 0 <= r < len(self._rows) else len(self._rows) - 1
        self._rows.insert(r + 1, self._rows[r] if self._rows else self._default_row())
        self._show(r + 1)
        self._emit()

    def remove_rows(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            del self._rows[r]
        if rows:
            self._show(rows[-1])
            self._emit()

    def move_row(self, step):
        r = self.table.currentRow()
        if 0 <= r < len(self._rows) and 0 <= r + step < len(self._rows):
            self._rows.insert(r + step, self._rows.pop(r))
            self._show(r + step)
            self._emit()


# ---- dialogs --------------------------------------------------------------------
class ListDialog(QDialog):
    """Pick IDs in order. Duplicates are allowed, e.g. two Full Restores."""

    def __init__(self, title, value, options: dict[str, str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Choose {title}")
        self.resize(620, 520)
        self.options = options
        self.chosen = QListWidget()
        self.chosen.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.chosen.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.available = QListWidget()
        self.available.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.search = QLineEdit(placeholderText="Search...", clearButtonEnabled=True)
        for id_ in split_values(value):
            self._item(self.chosen, id_)
        for id_ in options:
            self._item(self.available, id_)
        self.search.textChanged.connect(self._filter)
        self.available.itemDoubleClicked.connect(lambda i: self.add([i]))
        self.chosen.itemDoubleClicked.connect(lambda i: self.remove([i]))
        add = QPushButton("\u2190 Add", clicked=lambda: self.add(self.available.selectedItems()))
        remove = QPushButton("Remove \u2192", clicked=lambda: self.remove(self.chosen.selectedItems()))
        for b in (add, remove):
            b.setAutoDefault(False)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        grid = QGridLayout(self)
        grid.addWidget(QLabel("Chosen (drag to reorder)"), 0, 0)
        grid.addWidget(self.search, 0, 2)
        grid.addWidget(self.chosen, 1, 0)
        middle = QVBoxLayout()
        middle.addStretch(1)
        middle.addWidget(add)
        middle.addWidget(remove)
        middle.addStretch(1)
        grid.addLayout(middle, 1, 1)
        grid.addWidget(self.available, 1, 2)
        grid.addWidget(buttons, 2, 0, 1, 3)

    def _item(self, target, id_):
        name = self.options.get(id_, "")
        item = QListWidgetItem(f"{id_} - {name}" if name and name != id_ else id_, target)
        item.setData(Qt.ItemDataRole.UserRole, id_)

    def add(self, items):
        for i in items:
            self._item(self.chosen, i.data(Qt.ItemDataRole.UserRole))
        self.chosen.scrollToBottom()

    def remove(self, items):
        for i in items:
            self.chosen.takeItem(self.chosen.row(i))

    def _filter(self, text):
        for i in range(self.available.count()):
            item = self.available.item(i)
            item.setHidden(text.lower() not in item.text().lower())

    def value(self) -> str | None:
        return ",".join(self.chosen.item(i).data(Qt.ItemDataRole.UserRole)
                        for i in range(self.chosen.count())) or None


class FlagsDialog(QDialog):
    """Checklist of flags plus helpers for the item flags that carry a number."""

    def __init__(self, value, known: list[str], types: dict[str, str], item_flags=True, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose flags")
        self.resize(380, 520)
        self.search = QLineEdit(placeholderText="Search flags...", clearButtonEnabled=True)
        self.list = QListWidget()
        self._order = split_flags(value)
        for flag in dict.fromkeys(self._order + known):
            self._add(flag, flag in self._order)
        self.search.textChanged.connect(self._filter)

        self.custom = QLineEdit(placeholderText="Other flag")
        add_custom = QPushButton("Add", clicked=self._add_custom)
        self.fling = QSpinBox(minimum=1, maximum=999, value=30)
        add_fling = QPushButton("Set", clicked=lambda: self._set_only(
            "Fling_", f"Fling_{self.fling.value()}"))
        self.gift_type = QComboBox()
        self.gift_type.addItems(list(types))
        self.gift_power = QSpinBox(minimum=1, maximum=999, value=80)
        add_gift = QPushButton("Set", enabled=bool(types), clicked=lambda: self._set_only(
            "NaturalGift_", f"NaturalGift_{self.gift_type.currentText()}_{self.gift_power.value()}"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for b in (add_custom, add_fling, add_gift):
            b.setAutoDefault(False)

        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.list, 1)
        rows = [(self.custom, add_custom)]
        if item_flags:
            rows += [(QLabel("Fling power"), self.fling, add_fling),
                     (QLabel("Natural Gift"), self.gift_type, self.gift_power, add_gift)]
        for row in rows:
            box = QHBoxLayout()
            for w in row:
                box.addWidget(w)
            layout.addLayout(box)
        layout.addWidget(buttons)

    def _items(self):
        return [self.list.item(i) for i in range(self.list.count())]

    def _add(self, flag: str, checked: bool) -> QListWidgetItem:
        item = next((i for i in self._items() if i.text() == flag), None)
        if item is None:
            item = QListWidgetItem(flag, self.list)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        return item

    def _add_custom(self) -> None:
        for flag in split_flags(self.custom.text().replace("#", "")):
            self.list.scrollToItem(self._add(flag, True))
        self.custom.clear()

    def _set_only(self, prefix: str, flag: str) -> None:
        for item in self._items():
            if item.text().startswith(prefix):
                item.setCheckState(Qt.CheckState.Unchecked)
        self.list.scrollToItem(self._add(flag, True))

    def _filter(self, text: str) -> None:
        for item in self._items():
            item.setHidden(text.lower() not in item.text().lower())

    def value(self) -> str | None:
        on = [i.text() for i in self._items() if i.checkState() == Qt.CheckState.Checked]
        kept = [f for f in dict.fromkeys(self._order) if f in on]
        return ",".join(kept + [f for f in on if f not in kept]) or None


def make_editor(field: Field, refs, kind: str) -> QWidget:
    k = field.kind
    if k == CHOICE:
        ref = field.ref(0)
        w = ChoiceCombo(searchable=not ref.startswith("="), allow_new=allows_new(ref))
        w.set_options(refs.options(ref))
    elif k == BOOL:
        w = BoolEdit()
    elif k == LONGTEXT:
        w = LongEdit()
    elif k in (FLAGS, LIST):
        w = ListEdit(field, refs, kind)
    elif k == TUPLE:
        w = TupleEdit(field, refs)
    elif k in (GRID, COMMANDS):
        w = GridEdit(field, refs)
    else:
        w = TextEdit("q" if field.repeat else field.parts)
    w.setToolTip(field.tip)
    return w
