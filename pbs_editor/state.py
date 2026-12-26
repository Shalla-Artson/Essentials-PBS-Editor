"""One open file plus its undo history; every edit in the UI goes through here."""
from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QUndoCommand, QUndoStack

from .access import Whole
from .document import PROP, ROW, PbsDocument, PbsError, Section
from .references import replace_refs
from .schema import Field, Spec
from .validation import check_id, id_key


class _SectionEdit(QUndoCommand):
    def __init__(self, state, section, before, after, text, merge_key):
        super().__init__(text)
        self.state, self.section = state, section
        self.before, self.after, self.merge_key = before, after, merge_key

    def id(self):
        return 1

    def mergeWith(self, other):     # typing in one field is a single undo step
        if self.merge_key is None or self.merge_key != other.merge_key:
            return False
        self.after = other.after
        return True

    def _apply(self, snapshot):
        self.section.restore(snapshot)
        self.state.last_touched = self.section
        self.state.revision += 1
        self.state.section_changed.emit(self.section)

    def redo(self):
        self._apply(self.after)

    def undo(self):
        self._apply(self.before)


class _StructureEdit(QUndoCommand):
    def __init__(self, state, before, after, text, focus_before, focus_after):
        super().__init__(text)
        self.state, self.before, self.after = state, before, after
        self.focus_before, self.focus_after = focus_before, focus_after

    def _apply(self, snapshot, focus):
        self.state.doc.restore(snapshot)
        self.state.last_touched = focus
        self.state.revision += 1
        self.state.structure_changed.emit()

    def redo(self):
        self._apply(self.after, self.focus_after)

    def undo(self):
        self._apply(self.before, self.focus_before)


class EditorState(QObject):
    section_changed = pyqtSignal(object)    # one section's contents
    structure_changed = pyqtSignal()        # sections added, removed or changed in bulk
    renamed = pyqtSignal(str, str)          # old ID, new ID (not sent on undo/redo)

    def __init__(self, doc: PbsDocument, spec: Spec):
        super().__init__()
        self.doc, self.spec = doc, spec
        self.revision = 1
        self.undo_stack = QUndoStack(self)
        self.last_touched: Section | None = doc.sections[0] if doc.sections else None
        self._merge_token = 0

    def end_merge(self) -> None:
        """The next edit starts a new undo step."""
        self._merge_token += 1

    # ---- edits (raise PbsError when the input can't be stored) --------------
    def edit(self, section: Section, text: str, action, merge_key=None):
        """Run action() on a section as one undoable step."""
        before = section.state()
        try:
            result = action()
            after = section.state()
        finally:
            section.restore(before)
        if after != before:
            merge = (id(section), merge_key, self._merge_token) if merge_key else None
            self.undo_stack.push(_SectionEdit(self, section, before, after, text, merge))
        return result

    def set_value(self, access: Whole, field: Field, value: str | None, typing=False) -> None:
        self.edit(access.section, f"edit {field.name}",
                  lambda: access.set(field, value, self.doc.newline),
                  (getattr(access, "n", None), field.name) if typing else None)

    def check_id(self, new_id: str, ignore: Section | None = None) -> str:
        new_id = new_id.strip()
        problems = check_id(self.spec, new_id, None)
        if "#" in new_id or "]" in new_id or problems:
            raise PbsError(problems[0] if problems else "An ID can't contain # or ].")
        if self.spec.unique:
            key = id_key(self.spec, new_id)
            if any(id_key(self.spec, s.id) == key and s is not ignore for s in self.doc.sections):
                raise PbsError(f"{new_id} already exists in this file.")
        return new_id

    def rename(self, section: Section, new_id: str) -> None:
        old, new_id = section.id, self.check_id(new_id, section)
        if new_id != old:
            self.edit(section, f"rename {old}", lambda: section.set_header(new_id))
            self.renamed.emit(old, new_id)

    def _structure_edit(self, text, action, focus_before) -> None:
        before = self.doc.state()
        try:
            focus_after = action()
            after = self.doc.state()
        finally:
            self.doc.restore(before)
        self.undo_stack.push(
            _StructureEdit(self, before, after, text, focus_before, focus_after))

    def index_of(self, section) -> int:
        return next((i for i, s in enumerate(self.doc.sections) if s is section), -1)

    def add(self, new_id: str, after: Section | None = None, copy: bool = False) -> None:
        if not self.spec.records:
            new_id = self.check_id(new_id)
        pos = self.index_of(after) + 1 if after else len(self.doc.sections)
        if self.spec.kind == "facility_pokemon":
            pos = len(self.doc.sections)    # trainers refer to these by line number
        body = [ln for ln in after.body if ln.kind in (PROP, ROW)] if copy and after else []

        def action():
            section = self.doc.insert(pos, new_id, body)
            name = self.spec.by_name.get("Name")
            if not body and name in self.spec.fields and self.spec.id_field.code == "m":
                section.set("Name", new_id.replace("_", " ").title(), self.spec.order, self.doc.newline)
            return section
        self._structure_edit(f"add {new_id}", action, after)

    def delete(self, sections: list[Section]) -> None:
        if not sections:
            return
        first = min(self.index_of(s) for s in sections)

        def action():
            for s in sections:
                self.doc.remove(s)
            left = self.doc.sections
            return left[min(first, len(left) - 1)] if left else None
        names = sections[0].id if len(sections) == 1 else f"{len(sections)} entries"
        self._structure_edit(f"delete {names}", action, sections[0])

    def replace_refs(self, kind: str, old: str, new: str, game) -> None:
        """Point every mention of an ID in this file to its new name."""
        focus = self.last_touched

        def action():
            for s in self.doc.sections:
                replace_refs(s, self.spec, game, kind, old, new)
            return focus
        self._structure_edit(f"update {old} to {new}", action, focus)
