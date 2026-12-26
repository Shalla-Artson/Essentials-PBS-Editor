"""The editor for one file (table, search and form), and the tab that holds a kind's files."""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QInputDialog, QLabel,
                             QLineEdit, QMessageBox, QSplitter, QStackedWidget, QTableView, QVBoxLayout,
                             QWidget)

from ..access import Whole
from ..document import PbsError
from ..schema import FLAGS, LIST, LONGTEXT
from ..validation import validate_file
from .form import RecordForm
from .table import BLOCKS, ID, MAP_NAME, RecordDelegate, RecordFilter, RecordModel
from .widgets import ChoiceCombo, choose_dialog

SB = QMessageBox.StandardButton


class EditorPage(QWidget):
    rejected = pyqtSignal(str)
    edited = pyqtSignal()           # shortly after changes, once the user pauses
    issues_changed = pyqtSignal()

    def __init__(self, file, workspace, parent=None):
        super().__init__(parent)
        self.file, self.state, self.spec, self.workspace = file, file.state, file.spec, workspace
        self.refs = workspace.refs
        self._refs_version = self.refs.version
        self.issues = []

        self.model = RecordModel(self)
        self.proxy = RecordFilter(self.model, self)
        self.delegate = RecordDelegate(self)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setItemDelegate(self.delegate)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.verticalHeader().setVisible(not self.spec.records)
        header = self.table.horizontalHeader()
        header.setSortIndicatorClearable(True)      # third click = file order
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        for i, (title, what, field) in enumerate(self.model.columns):
            width = max(self.fontMetrics().horizontalAdvance(title) + 34, 70)
            if what == ID:
                width = 60 if self.spec.records else 160
            elif what == BLOCKS or (field and field.kind == LONGTEXT):
                width = 500
            elif what == MAP_NAME:
                width = 180
            elif title == "Name" or (field and (field.multi or field.ref(0))):
                width = max(width, 140)
            elif title == "Flags" or (field and field.kind == LIST):
                width = max(width, 180)
            self.table.setColumnWidth(i, width)

        self.search = QLineEdit(placeholderText="Search... (Ctrl+F)", clearButtonEnabled=True)
        self.search_in = QComboBox()
        self.search_in.addItems(["All fields", *self.model.titles()])
        self.count = QLabel()
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.search_in)
        top.addWidget(self.count)
        left = QWidget()
        box = QVBoxLayout(left)
        box.setContentsMargins(0, 0, 0, 0)
        if file.error:
            error = QLabel(f"{file.name} can't be opened: {file.error}", wordWrap=True)
            error.setStyleSheet("color: #c03030; font-weight: bold")
            box.addWidget(error)
        box.addLayout(top)
        box.addWidget(self.table)

        self.form = RecordForm(self)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self.form)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([900, 480])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 0)
        layout.addWidget(splitter)

        self.search_timer = QTimer(self, singleShot=True, interval=150)
        self.search_timer.timeout.connect(self.apply_search)
        self.search.textChanged.connect(lambda: self.search_timer.start())
        self.search_in.currentIndexChanged.connect(self.apply_search)
        self.edit_timer = QTimer(self, singleShot=True, interval=300)
        self.edit_timer.timeout.connect(self.edited)
        self.state.section_changed.connect(lambda _: self.edit_timer.start())
        self.state.structure_changed.connect(self._structure_changed)
        self.table.selectionModel().currentRowChanged.connect(self._row_changed)
        self.model.rejected.connect(self.rejected)
        self.form.rejected.connect(self.rejected)
        self.delegate.form_requested.connect(self.edit_in_form)
        self.select(self.state.last_touched)
        self.update_count()

    # ---- commands ------------------------------------------------------------
    def commit(self) -> bool:
        """Finish a cell or ID that is still being typed."""
        if (w := QApplication.focusWidget()) and self.isAncestorOf(w) and w is not self.table:
            view = w.parent()
            while view is not None and not isinstance(view, QAbstractItemView):
                view = view.parent()
            if view is not None:
                view.setFocus()     # closes and stores an open cell editor
        return self.form.commit_pending()

    def selected_sections(self):
        rows = sorted(self.proxy.mapToSource(i).row()
                      for i in self.table.selectionModel().selectedRows())
        return [self.state.doc.sections[r] for r in rows]

    def add(self, copy=False):
        if self.file.error or not self.commit():
            return
        source = self.form.section
        if copy and source is None:
            return
        if self.spec.records:
            # A new line starts as a copy, so that it is valid from the beginning.
            new_id = source.id if source else self.spec.separator.join(
                next(iter(self.refs.options(f.ref(0))), "1") for f in self.spec.fields)
        else:
            suggestion = source.id if copy else ""
            if copy and self.spec.id_field.code == "m":
                suggestion += "_2"
            new_id, ok = QInputDialog.getText(
                self, "Duplicate" if copy else "Add", f"New ID ({self.spec.id_hint}):", text=suggestion)
            if not ok:
                return
        try:
            self.state.add(new_id, source, copy)
        except PbsError as e:
            QMessageBox.critical(self, "Can't add this", str(e))

    def delete(self):
        self.commit()
        sections = self.selected_sections()
        if not sections:
            return
        warning = ""
        if self.spec.kind == "facility_pokemon":
            warning = ("Facility trainers choose their Pokémon by line number (PokemonNos). Deleting a "
                       "line shifts every Pokémon after it.")
        else:
            used = [f"{s.id}: {n} places" for s in sections
                    if (n := len(self.refs.uses(self.spec.kind, s.id)))]
            if used:
                warning = "Other entries still refer to:\n" + "\n".join(used[:15])
        if warning and QMessageBox.question(self, "Delete", warning + "\n\nDelete anyway?",
                                            SB.Yes | SB.No, SB.No) != SB.Yes:
            return
        self.state.delete(sections)

    def undo_redo(self, undo: bool):
        if not self.commit():
            return
        stack = self.state.undo_stack
        if not (stack.canUndo() if undo else stack.canRedo()):
            return
        self.state.end_merge()
        stack.undo() if undo else stack.redo()
        self.select(self.state.last_touched)

    def edit_in_form(self, section, field):
        """Double-clicked a cell that needs more room: use a dialog, or the form."""
        if field and field.kind in (FLAGS, LIST):
            access = Whole(section, self.spec)
            dialog = choose_dialog(field, access.get(field), self.refs, self.spec.kind, self)
            if dialog.exec():
                self.state.set_value(access, field, dialog.value())
            return
        self.select(section)
        target = self.form.widgets[field.name] if field else self.form.blocks
        self.form.ensureWidgetVisible(target)
        target.setFocus()

    # ---- keeping the views in sync ---------------------------------------------
    def select(self, section) -> None:
        row = self.model.row_of(section) if section is not None else -1
        index = self.proxy.mapFromSource(self.model.index(row, 0)) if row >= 0 else None
        if index is not None and not index.isValid():
            self.search.clear()         # hidden by the search
            self.apply_search()
            index = self.proxy.mapFromSource(self.model.index(row, 0))
        if index is not None and index.isValid():
            column = max(0, self.table.currentIndex().column())
            self.table.setCurrentIndex(index.siblingAtColumn(column))
            self.table.scrollTo(index)
        self.form.set_section(section if row >= 0 else None)

    def _row_changed(self, current, _previous=None):
        if current.isValid():
            self.form.set_section(self.state.doc.sections[self.proxy.mapToSource(current).row()])

    def _structure_changed(self):
        self.proxy.invalidate()
        self.select(self.state.last_touched)
        self.update_count()
        self.edit_timer.start()

    def apply_search(self):
        section = self.form.section
        self.proxy.set_search(self.search.text(), self.search_in.currentIndex() - 1)
        self.update_count()
        if section is not None:
            index = self.proxy.mapFromSource(self.model.index(self.model.row_of(section), 0))
            if index.isValid():
                self.table.scrollTo(index)

    def update_count(self):
        self.count.setText(f"{self.proxy.rowCount()} / {self.model.rowCount()}")

    def refresh(self):
        """Take over changes made in other tabs, then check the file."""
        self.edit_timer.stop()
        if self._refs_version != self.refs.version:
            self._refs_version = self.refs.version
            self.form.reload_options()
        else:
            self.form.show_extra()
        self.issues = validate_file(self.file, self.refs)
        self.model.set_issues(self.issues)
        self.issues_changed.emit()


class KindTab(QWidget):
    """One tab. Pages are only built when their file is first shown."""
    page_changed = pyqtSignal()

    def __init__(self, files, workspace, connect_page, parent=None):
        super().__init__(parent)
        self.files, self.workspace, self.connect_page = files, workspace, connect_page
        self.pages: dict[int, EditorPage] = {}
        self.current = files[0]
        self.stack = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        self.picker = None
        if len(files) > 1:
            self.picker = ChoiceCombo(searchable=True)
            self.picker.setMinimumWidth(320)
            self.picker.edited.connect(self._picked)
            row = QHBoxLayout()
            row.setContentsMargins(6, 0, 0, 0)
            row.addWidget(QLabel("File"))
            row.addWidget(self.picker)
            row.addWidget(QLabel(f"{len(files)} files"))
            row.addStretch(1)
            layout.addLayout(row)
            self.show_file_names()
        layout.addWidget(self.stack)

    def show_file_names(self):
        """Files with unsaved changes get a star."""
        if self.picker:
            self.picker.set_options({f.name: "" if f.state.undo_stack.isClean() else "unsaved *"
                                     for f in self.files})
            self.picker.set_value(self.current.name)

    def _picked(self, name, _typing):
        file = next((f for f in self.files if f.name == name), None)
        if file is None:
            self.picker.set_value(self.current.name)
            return
        if page := self.pages.get(id(self.current)):
            page.commit()
        self.show_file(file)
        self.page_changed.emit()

    def show_file(self, file):
        self.current = file
        if self.picker:
            self.picker.set_value(file.name)
        self.stack.setCurrentWidget(self.page())

    def page(self) -> EditorPage:
        page = self.pages.get(id(self.current))
        if page is None:
            page = self.pages[id(self.current)] = EditorPage(self.current, self.workspace)
            self.connect_page(page)
            self.stack.addWidget(page)
            self.stack.setCurrentWidget(page)
        return page
