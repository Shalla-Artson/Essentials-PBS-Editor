"""Reads and writes schema fields in sections, blocks and list lines.

A value is always a string or None (not in the file). Properties that take up
several lines use one line of the string per line of the file.
"""
from __future__ import annotations

from dataclasses import replace

from .document import COMMENT, PROP, ROW, Line, PbsError, Section, clean_value, parse_line
from .schema import COMMAND_FIELDS, COMMANDS, Field, Spec, spans

INDENT = "    "


def block_starts(section: Section, spec: Spec) -> list[int]:
    if not spec.block:
        return []
    return [i for i, ln in enumerate(section.body) if spec.block.is_start(ln)]


class Whole:
    """The section itself (without what belongs to its blocks)."""

    def __init__(self, section: Section, spec: Spec):
        self.section, self.spec = section, spec

    def _bounds(self):
        """(first line, end, end of the area where new properties go)"""
        starts = block_starts(self.section, self.spec)
        end = len(self.section.body)
        return 0, end, starts[0] if starts else end

    def _order(self):
        return self.spec.order

    indent = ""

    def get(self, field: Field) -> str | None:
        s = self.section
        if self.spec.records:
            i = self.spec.fields.index(field)
            parts = [t for _, _, t in spans(s.header.value, self.spec.separator)]
            return parts[i] or None if i < len(parts) else None
        lo, hi, _ = self._bounds()
        if field.kind == COMMANDS:
            found = [f"{ln.key} = {ln.value}" for ln in s.body[lo:hi]
                     if ln.kind == PROP and ln.key in COMMAND_FIELDS]
        elif field.rows:
            found = [ln.value for ln in s.body[lo:hi] if ln.kind == ROW]
        elif field.multi:
            found = [ln.value for ln in s.body[lo:hi] if ln.kind == PROP and ln.key == field.name]
        else:
            return s.get(field.name, lo, hi)
        return "\n".join(found) or None

    def set(self, field: Field, value: str | None, newline: str) -> None:
        s = self.section
        if self.spec.records:
            self._set_part(field, value)
            return
        lo, hi, insert_hi = self._bounds()
        common = dict(newline=newline, lo=lo, hi=hi)
        values = value.split("\n") if value else []
        if field.kind == COMMANDS:
            s.set_lines(values, lambda ln: ln.kind == PROP and ln.key in COMMAND_FIELDS,
                        lambda ln: f"{ln.key} = {ln.value}", self._build_command,
                        "\0commands", self._order(), **common)
        elif field.rows:
            s.set_lines(values, lambda ln: ln.kind == ROW, lambda ln: ln.value, self._build_row,
                        **common)
        else:
            exists = any(ln.kind == PROP and ln.key == field.name for ln in s.body[lo:hi])
            if not exists:
                common["hi"] = insert_hi
            if field.multi:
                s.set_repeated(field.name, values, self._order(), indent=self.indent, **common)
            else:
                s.set(field.name, value, self._order(), indent=self.indent, **common)

    def _set_part(self, field: Field, value: str | None) -> None:
        sep, i = self.spec.separator, self.spec.fields.index(field)
        value = clean_value(value) or ""
        if sep in value:
            raise PbsError(f"'{sep}' separates the values on a line, so it can't be used here.")
        parts = [t for _, _, t in spans(self.section.header.value, sep)]
        parts += [""] * (len(self.spec.fields) - len(parts))
        parts[i] = value
        self.section.set_header(sep.join(parts))

    def _build_row(self, text, old, sibling) -> Line:
        if old:
            return replace(old, value=text)
        return Line(ROW, sibling.prefix if sibling and sibling.kind == ROW else self.indent, text)

    def _build_command(self, text, old, sibling) -> Line:
        line = parse_line(text)
        if line.kind != PROP:
            raise PbsError("A command needs a name and a value.")
        like = old or sibling
        indent = like.prefix[:len(like.prefix) - len(like.prefix.lstrip())] if like else INDENT
        return replace(line, prefix=indent + line.prefix.lstrip(),
                       suffix=old.suffix if old else "", eol=old.eol if old else "\n")


class Part(Whole):
    """Block number n of a section."""

    def __init__(self, section, spec, n: int):
        super().__init__(section, spec)
        self.n = n

    @property
    def indent(self):
        return INDENT

    def _bounds(self):
        starts = block_starts(self.section, self.spec)
        end = starts[self.n + 1] if self.n + 1 < len(starts) else len(self.section.body)
        return starts[self.n] + 1, end, end

    def _order(self):
        return tuple(f.name for f in self.spec.block.fields)

    def _header_index(self) -> int:
        return block_starts(self.section, self.spec)[self.n]

    def get(self, field: Field) -> str | None:
        if field is self.spec.block.header:
            value = self.section.body[self._header_index()].value
            return value.strip("<> ") if self.spec.block.style == "angle" else value
        return super().get(field)

    def set(self, field: Field, value: str | None, newline: str) -> None:
        if field is not self.spec.block.header:
            super().set(field, value, newline)
            return
        value = clean_value(value)
        if not value:
            raise PbsError(f"{field.name} can't be empty.")
        style = self.spec.block.style
        if style == "bare" and value[:1].isdigit():
            raise PbsError("Choose an encounter type.")
        i = self._header_index()
        self.section.body[i] = replace(self.section.body[i],
                                       value=f"<{value}>" if style == "angle" else value)


def block_labels(section: Section, spec: Spec) -> list[str]:
    return [section.body[i].value.strip("<>") for i in block_starts(section, spec)]


def add_block(section: Section, spec: Spec, value: str, newline: str) -> int:
    block = spec.block
    if block.style == "key":
        line = Line(PROP, f"{block.header.name} = ", value, key=block.header.name)
    else:
        line = Line(ROW, "", f"<{value}>" if block.style == "angle" else value)
    section.body.append(replace(line, eol=newline))
    section.fix_line_ends(newline)
    return len(block_starts(section, spec)) - 1


def _slices(section, spec):
    starts = block_starts(section, spec)
    ends = [*starts[1:], len(section.body)]
    head = section.body[:starts[0]] if starts else list(section.body)
    return head, [section.body[a:b] for a, b in zip(starts, ends)]


def _rebuild(section, head, groups, newline):
    no_final_break = bool(section.body) and not section.body[-1].eol
    lines = [replace(ln, eol=ln.eol or newline) for g in (head, *groups) for ln in g]
    if no_final_break and lines:
        lines[-1] = replace(lines[-1], eol="")
    section.body = lines


def remove_block(section, spec, n, newline) -> None:
    head, groups = _slices(section, spec)
    # Comments after the block's last property are kept, as they may be about the next one.
    tail = []
    while groups[n] and groups[n][-1].kind == COMMENT:
        tail.insert(0, groups[n].pop())
    target = groups[n - 1] if n else head
    target.extend(tail)
    del groups[n]
    _rebuild(section, head, groups, newline)


def move_block(section, spec, n, to, newline) -> None:
    head, groups = _slices(section, spec)
    groups.insert(to, groups.pop(n))
    _rebuild(section, head, groups, newline)


def copy_block(section, spec, n, newline) -> int:
    head, groups = _slices(section, spec)
    groups.insert(n + 1, [ln for ln in groups[n] if ln.kind != COMMENT])
    _rebuild(section, head, groups, newline)
    return n + 1
