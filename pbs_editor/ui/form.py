"""Detail form for the selected entry, including its blocks (Pokemon, Points, Particles...)."""
from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QScrollArea, QToolButton, QVBoxLayout, QWidget)

from ..access import (Part, Whole, add_block, block_labels, copy_block, move_block, remove_block)
from ..document import PbsError
from ..schema import ID_RE, default_text, split_values
from .widgets import ChoiceCombo, LongEdit, TupleEdit, install_filter, make_editor


class FieldForm(QWidget):
    """One editor per field, for a section or for one of its blocks."""
    rejected = pyqtSignal(str)

    def __init__(self, page, fields, parent=None):
        super().__init__(parent)
        self.page, self.state, self.fields = page, page.state, fields
        self.access: Whole | None = None
        self.widgets: dict[str, QWidget] = {}
        self.form = QFormLayout(self)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for f in fields:
            w = self.widgets[f.name] = make_editor(f, page.refs, page.spec.kind)
            w.edited.connect(lambda value, typing, f=f: self._edited(f, value, typing))
            if isinstance(w, LongEdit):
                w.rejected.connect(self.rejected)
            label = QLabel(f.name)
            label.setToolTip(f.tip)
            self.form.addRow(label, w)

    def _edited(self, field, value, typing):
        if self.access is None:
            return
        try:
            self.state.set_value(self.access, field, value, typing)
        except PbsError as e:
            self.rejected.emit(str(e))
            self.show_values(self.access)

    def show_values(self, access: Whole | None) -> None:
        self.access = None      # nothing below may be mistaken for an edit
        section = access.section if access else None
        refs, spec = self.page.refs, self.page.spec
        for f in self.fields:
            w = self.widgets[f.name]
            default = default_text(spec.kind, section, f, refs.game.sell_divisor)
            hint = f"default: {default}" if default else "not set"
            if spec.kind == "items" and f.name == "Description" and section:
                move = next((s.get("Description") for file in refs.files if file.spec.kind == "moves"
                             for s in file.state.doc.sections if s.id == section.get("Move")), None) \
                    if section.get("Move") else None
                hint = f"uses the move's: {move}" if move else hint
            w.set_hint(hint)
            w.set_value(access.get(f) if access else None)
            if f.when and section is not None:
                here = "global" if section.id.strip("0") == "" else "player"
                self.form.setRowVisible(w, f.when == here or access.get(f) is not None)
        self.access = access

    def reload_options(self) -> None:
        for f in self.fields:
            w = self.widgets[f.name]
            if isinstance(w, ChoiceCombo):
                w.set_options(self.page.refs.options(f.ref(0)))
            elif hasattr(w, "set_options"):
                w.set_options(self.page.refs)

    def commit(self) -> None:
        for w in self.widgets.values():
            if isinstance(w, (ChoiceCombo, TupleEdit)):
                w.commit()


class BlockEditor(QGroupBox):
    """List of a section's blocks, with a form for the selected one."""
    rejected = pyqtSignal(str)

    def __init__(self, page, parent=None):
        super().__init__(page.spec.block.title, parent)
        self.page, self.state, self.spec = page, page.state, page.spec
        self.section = None
        self._loading = False
        self.list = QListWidget()
        self.list.setFixedHeight(130)
        self.list.currentRowChanged.connect(self._selected)
        buttons = QVBoxLayout()
        buttons.setSpacing(1)
        for text, tip, slot in (("+", "Add", self.add), ("\u29c9", "Duplicate", self.copy),
                                ("\u2212", "Remove", self.remove),
                                ("\u2191", "Move up", lambda: self.move(-1)),
                                ("\u2193", "Move down", lambda: self.move(1))):
            b = QToolButton(text=text, toolTip=tip)
            b.setFixedWidth(24)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.fields = FieldForm(page, (self.spec.block.header, *self.spec.block.fields))
        self.fields.rejected.connect(self.rejected)
        top = QHBoxLayout()
        top.addWidget(self.list, 1)
        top.addLayout(buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.fields)

    def show_section(self, section) -> None:
        row = max(self.list.currentRow(), 0) if section is self.section else 0
        self.section = section
        labels = block_labels(section, self.spec) if section else []
        self._loading = True
        self.list.clear()
        self.list.addItems(labels)
        self.list.setCurrentRow(min(row, len(labels) - 1))
        self._loading = False
        self._show_fields()

    def _selected(self, _row):
        if not self._loading:
            self.fields.commit()
            self.state.end_merge()
            self._show_fields()

    def _show_fields(self):
        row = self.list.currentRow()
        self.fields.setVisible(row >= 0)
        self.fields.show_values(Part(self.section, self.spec, row) if row >= 0 else None)

    def _run(self, text, action, focus=None):
        """Edit the blocks, then select block number 'focus' or the one action() returns."""
        try:
            result = self.state.edit(self.section, text, action)
        except PbsError as e:
            self.rejected.emit(str(e))
            return
        row = focus if focus is not None else result
        self.list.setCurrentRow(min(row, self.list.count() - 1))

    def _new_header(self) -> str:
        labels = block_labels(self.section, self.spec)
        kind, refs = self.spec.kind, self.page.refs
        if kind == "encounters":
            used = {split_values(label)[0] for label in labels}
            return next((t for t in refs.options("@EncounterType") if t not in used), "Land")
        if kind == "trainers":
            level = (split_values(labels[-1]) + ["5", "5"])[1] if labels else "5"
            return f"{next(iter(refs.entries('pokemon')), 'BULBASAUR')},{level}"
        if kind == "town_map":
            return "0,0,New point"
        n = 1
        while f"Particle {n}" in labels:
            n += 1
        return f"Particle {n}"

    def add(self):
        if self.section is not None:
            nl, value = self.state.doc.newline, self._new_header()
            self._run(f"add {value}", lambda: add_block(self.section, self.spec, value, nl))

    def copy(self):
        row = self.list.currentRow()
        if row >= 0:
            self._run("duplicate block",
                      lambda: copy_block(self.section, self.spec, row, self.state.doc.newline))

    def remove(self):
        row = self.list.currentRow()
        if row >= 0:
            self._run("remove block", lambda: remove_block(self.section, self.spec, row,
                                                           self.state.doc.newline), focus=row)

    def move(self, step):
        row = self.list.currentRow()
        if row >= 0 and 0 <= row + step < self.list.count():
            self._run("move block", lambda: move_block(self.section, self.spec, row, row + step,
                                                       self.state.doc.newline), focus=row + step)


class RecordForm(QScrollArea):
    rejected = pyqtSignal(str)

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page, self.state, self.spec, self.section = page, page.state, page.spec, None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.setWidget(self.body)
        layout = QVBoxLayout(self.body)

        self.id_edit = QLineEdit()
        self.id_edit.setToolTip(self.spec.id_hint)
        self.id_edit.editingFinished.connect(self.commit_pending)
        install_filter(self.id_edit)
        self.id_name = QLabel()
        if not self.spec.records:
            head = QFormLayout()
            head.addRow("[ID]", self.id_edit)
            hint = QLabel(self.spec.id_hint, wordWrap=True)
            hint.setStyleSheet("color: gray; font-size: 8pt")
            head.addRow("", hint)
            layout.addLayout(head)

        self.fields = FieldForm(page, self.spec.fields)
        self.widgets = self.fields.widgets
        self.fields.rejected.connect(self.rejected)
        layout.addWidget(self.fields)
        self.blocks = None
        if self.spec.block:
            self.blocks = BlockEditor(page)
            self.blocks.rejected.connect(self.rejected)
            layout.addWidget(self.blocks)
        self.extra = QLabel(wordWrap=True)
        self.extra.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.extra)
        layout.addStretch(1)
        self.state.section_changed.connect(lambda s: self.refresh() if s is self.section else None)

    def commit_pending(self) -> bool:
        """Apply an ID or dropdown text that is still being typed."""
        self.fields.commit()
        if self.blocks:
            self.blocks.fields.commit()
        s = self.section
        if s is None or self.spec.records or self.id_edit.text().strip() == s.id:
            return True
        try:
            self.state.rename(s, self.id_edit.text())
        except PbsError as e:
            self.id_edit.setText(s.id)
            self.rejected.emit(str(e))
            return False
        return True

    def set_section(self, section) -> None:
        if section is not self.section:
            self.commit_pending()
            self.state.end_merge()
            self.verticalScrollBar().setValue(0)
        self.section = section
        self.refresh()

    def reload_options(self) -> None:
        self.fields.reload_options()
        if self.blocks:
            self.blocks.fields.reload_options()
        self.refresh()

    def refresh(self) -> None:
        s = self.section
        self.body.setEnabled(s is not None)
        if self.id_edit.text().strip() != (s.id if s else ""):
            self.id_edit.setText(s.id if s else "")
        self.fields.show_values(Whole(s, self.spec) if s else None)
        if self.blocks:
            self.blocks.show_section(s)
        self.show_extra()

    def show_extra(self) -> None:
        """Unknown properties, and which files use this ID."""
        s, lines = self.section, []
        if s is not None and not self.spec.records:
            if self.spec.kind == "other":
                lines += ["<b>Contents</b>", *(_escape(ln.text) for ln in s.body)]
            uses = self.page.refs.describe_uses(self.spec.kind, s.id)
            if uses:
                lines += ["<b>Used by</b>", *map(_escape, uses[:12])]
                if len(uses) > 12:
                    lines.append(f"...and {len(uses) - 12} more")
        self.extra.setText("<br>".join(lines))


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")
