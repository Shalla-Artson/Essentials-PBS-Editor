"""Table model, search filter and cell editors."""
from __future__ import annotations

from PyQt6.QtCore import (QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, QTimer,
                          pyqtSignal)
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QLineEdit, QStyledItemDelegate

from ..access import Whole, block_labels
from ..document import PbsError
from ..schema import (BOOL, CHOICE, COMMANDS, FLAGS, GRID, LIST, LONGTEXT, NUMBER, default_text,
                      parse_bool, split_values)
from ..validation import ERROR
from .widgets import ChoiceCombo, allows_new, restrict

SORT_ROLE = Qt.ItemDataRole.UserRole + 1
ID, FIELD, BLOCKS, MAP_NAME = "id", "field", "blocks", "map name"
_CELL_LIMIT = 200       # Bulbasaur's tutor moves needn't be laid out in full for a table cell


class RecordModel(QAbstractTableModel):
    rejected = pyqtSignal(str)

    def __init__(self, page):
        super().__init__(page)
        self.page, self.state, self.spec = page, page.state, page.spec
        # (title, what it shows, field)
        self.columns = [("No." if self.spec.records else "ID", ID, None)]
        if self.spec.id_field.ref(0) == "map" or self.spec.kind == "dungeon_tilesets":
            self.columns.append(("Map" if self.spec.kind == "encounters" else "Note", MAP_NAME, None))
        self.columns += [(f.name, FIELD, f) for f in self.spec.fields]
        if self.spec.block:
            self.columns.append((self.spec.block.title, BLOCKS, None))
        self.issues: dict[tuple[int, str], list] = {}
        self._rows: dict[int, int] = {}
        self._index_rows()
        self.state.section_changed.connect(self._section_changed)
        self.state.structure_changed.connect(self._reset)

    def titles(self) -> list[str]:
        return [c[0] for c in self.columns]

    def _index_rows(self):
        self._rows = {id(s): i for i, s in enumerate(self.state.doc.sections)}

    def row_of(self, section) -> int:
        return self._rows.get(id(section), -1)

    def _reset(self):
        self.beginResetModel()
        self.issues = {}
        self._index_rows()
        self.endResetModel()

    def _section_changed(self, section):
        row = self.row_of(section)
        if row >= 0:
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.columns) - 1))

    def set_issues(self, issues):
        self.issues = {}
        for i in issues:
            if i.section is not None:
                self.issues.setdefault((id(i.section), i.key), []).append(i)
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(self.rowCount() - 1, len(self.columns) - 1),
                                  [Qt.ItemDataRole.BackgroundRole])

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.state.doc.sections)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, n, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.columns[n][0]
            if role == Qt.ItemDataRole.ToolTipRole and self.columns[n][2]:
                return self.columns[n][2].tip
        elif role == Qt.ItemDataRole.DisplayRole:
            return str(n + 1)
        return None

    def flags(self, index):
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        _, what, field = self.columns[index.column()]
        if what == ID and self.spec.records or what == MAP_NAME:
            return flags
        if field and field.kind == BOOL:
            return flags | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsUserTristate
        return flags | Qt.ItemFlag.ItemIsEditable

    def raw(self, row: int, column: int) -> str | None:
        section = self.state.doc.sections[row]
        _, what, field = self.columns[column]
        if what == ID:
            # Facility trainers refer to Pokemon by line number, counting from 0
            return str(row) if self.spec.records else section.id
        if what == BLOCKS:
            return " | ".join(block_labels(section, self.spec)) or None
        if what == MAP_NAME:
            if self.spec.kind == "dungeon_tilesets":
                return section.header.suffix.lstrip(" ]\t").lstrip("# ") or None
            number = (split_values(section.id) or [""])[0]
            return self.page.refs.options("map").get(str(int(number)) if number.isdecimal() else "")
        value = Whole(section, self.spec).get(field)
        return value.replace("\n", " | ") if value and field.multi else value

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        R = Qt.ItemDataRole
        if role not in (R.DisplayRole, R.EditRole, SORT_ROLE, R.CheckStateRole, R.BackgroundRole,
                        R.ToolTipRole):
            return None
        section = self.state.doc.sections[index.row()]
        title, what, field = self.columns[index.column()]
        kind = field.kind if field else None
        if role == R.BackgroundRole or role == R.ToolTipRole:
            key = (self.spec.block.header.name if what == BLOCKS else "ID" if what == ID else title)
            issues = self.issues.get((id(section), key), [])
            if what == BLOCKS:
                names = {f.name for f in self.spec.block.fields}
                issues = issues + [i for (s, k), found in self.issues.items()
                                   if s == id(section) and k in names for i in found]
            if role == R.BackgroundRole:
                if not issues:
                    return None
                bad = any(i.severity == ERROR for i in issues)
                return QColor(220, 50, 50, 90) if bad else QColor(230, 170, 0, 80)
            if issues:
                return "\n".join(i.message for i in issues[:10])
        value = self.raw(index.row(), index.column())
        if role == R.DisplayRole:
            if kind == BOOL and parse_bool(value) is not None:
                return ""       # the check box says it all
            if kind == BOOL and value is None:
                return "default"
            if kind == CHOICE and field.ref(0) == "map" and value:
                name = self.page.refs.options("map").get(value)
                return f"{value} - {name}" if name else value
            return (value or "")[:_CELL_LIMIT]
        if role == R.EditRole:
            return value or ""
        if role == SORT_ROLE:
            text = value or ""
            if what == ID or kind == NUMBER or (field and field.ref(0) == "map"):
                try:
                    return float(text) if text else float("-inf")
                except ValueError:
                    pass
            return text.lower()
        if role == R.CheckStateRole and kind == BOOL:
            b = parse_bool(value)
            return (Qt.CheckState.PartiallyChecked if b is None
                    else Qt.CheckState.Checked if b else Qt.CheckState.Unchecked)
        if role == R.ToolTipRole:
            if value is None and field:
                default = default_text(self.spec.kind, section, field,
                                       self.page.refs.game.sell_divisor)
                return f"Not set. Default: {default}" if default else None
            return value.replace(",", ", ") if value and len(value) > 20 else None
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        section = self.state.doc.sections[index.row()]
        _, what, field = self.columns[index.column()]
        try:
            if role == Qt.ItemDataRole.CheckStateRole:
                check = Qt.CheckState(value)
                value = (None if check == Qt.CheckState.PartiallyChecked
                         else "true" if check == Qt.CheckState.Checked else "false")
            elif role != Qt.ItemDataRole.EditRole:
                return False
            if what == ID:
                self.state.rename(section, value)
            elif what == FIELD:
                self.state.set_value(Whole(section, self.spec), field, value or None)
        except PbsError as e:
            self.rejected.emit(str(e))
            return False
        return True


class RecordFilter(QSortFilterProxyModel):
    def __init__(self, model, parent=None):
        super().__init__(parent)
        self._words: list[str] = []
        self._column = -1
        self.setSortRole(SORT_ROLE)
        # Rows must not jump or vanish while one of their fields is being typed in.
        self.setDynamicSortFilter(False)
        self.setSourceModel(model)

    def set_search(self, text: str, column: int) -> None:
        self._words, self._column = text.lower().split(), column
        self.invalidate()

    def filterAcceptsRow(self, row, parent):
        if not self._words:
            return True
        model = self.sourceModel()
        if self._column >= 0:
            text = model.raw(row, self._column) or ""
        else:
            section = model.state.doc.sections[row]
            text = section.cache.get("search")
            if text is None:
                parts = [section.header.value, section.header.suffix, *(ln.value for ln in section.body)]
                text = section.cache["search"] = " ".join(parts).lower()
            names = [i for i, c in enumerate(model.columns)
                     if c[1] == MAP_NAME or (c[2] and c[2].ref(0) == "map")]
            for i in names:
                text += " " + (model.data(model.index(row, i)) or "")
        text = text.lower()
        return all(w in text for w in self._words)

    def lessThan(self, a, b):
        x, y = a.data(SORT_ROLE), b.data(SORT_ROLE)
        if type(x) is not type(y):      # numbers before (invalid) text
            return isinstance(x, float)
        return x < y


class RecordDelegate(QStyledItemDelegate):
    form_requested = pyqtSignal(object, object)     # section, field: too complex for a table cell

    def __init__(self, page):
        super().__init__(page)
        self.page = page

    def createEditor(self, parent, option, index):
        model = self.page.model
        _, what, field = model.columns[index.column()]
        if what == ID:
            return QLineEdit(parent)
        if what == BLOCKS or field.kind in (FLAGS, LIST, GRID, COMMANDS):
            section = self.page.state.doc.sections[index.model().mapToSource(index).row()]
            QTimer.singleShot(0, lambda: self.form_requested.emit(section, field))
            return None
        if field.kind == CHOICE:
            ref = field.ref(0)
            combo = ChoiceCombo(searchable=not ref.startswith("="), allow_new=allows_new(ref),
                                parent=parent)
            combo.set_options(self.page.refs.options(ref))
            combo.edited.connect(lambda *_: self.commitData.emit(combo))
            if not combo.isEditable():
                QTimer.singleShot(0, combo.showPopup)
            return combo
        edit = QLineEdit(parent)
        restrict(edit, field.parts if field.kind == NUMBER else "q")
        return edit

    def setEditorData(self, editor, index):
        value = index.data(Qt.ItemDataRole.EditRole)
        editor.set_value(value) if isinstance(editor, ChoiceCombo) else editor.setText(value)

    def setModelData(self, editor, model, index):
        if isinstance(editor, ChoiceCombo):
            editor.blockSignals(True)
            editor.commit()
            editor.blockSignals(False)
            model.setData(index, editor.value() or "")
        else:
            model.setData(index, editor.text())
