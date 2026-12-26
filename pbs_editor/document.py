"""Lossless reader/writer for PBS files (no Qt in here).

Every physical line is kept verbatim. Editing a property only rewrites the
value part of its own line, so an unedited file is written back byte for byte.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

BOM = b"\xef\xbb\xbf"
COMMENT, BLANK, HEADER, PROP, ROW = "comment", "blank", "header", "prop", "row"

_LINE = re.compile(r"[^\n]*\n|[^\n]+")
_TRAILING_COMMENT = re.compile(r"\s*#.*$", re.S)
_HEADER = re.compile(r"^(\s*\[\s*)(.*?)(\s*\]\s*)$")
_PROP = re.compile(r"^(\s*)(\w+)(\s*=\s*)(.*?)(\s*)$")
_ROW = re.compile(r"^(\s*)(.*?)(\s*)$", re.S)
_SEPARATOR = re.compile(r"^\s*#\s*[-=#*~]{3,}\s*$")

DEFAULT_SEPARATOR = "#-------------------------------"


class PbsError(ValueError):
    """The file or a value cannot be represented in PBS format."""


@dataclass(frozen=True)
class Line:
    """prefix + value + suffix is the exact text of the line.

    ROW is any line that isn't a comment, [header] or Key = Value: encounter
    slots, <Particle> headers, map connections and so on.
    """
    kind: str
    prefix: str = ""
    value: str = ""
    suffix: str = ""    # everything after the value, e.g. "]" or a trailing comment
    key: str = ""
    eol: str = "\n"

    @property
    def text(self) -> str:
        return self.prefix + self.value + self.suffix

    @property
    def is_separator(self) -> bool:
        return self.kind == COMMENT and bool(_SEPARATOR.match(self.value))

    @property
    def is_filler(self) -> bool:
        return self.kind == BLANK or self.is_separator


def parse_line(text: str, eol: str = "\n") -> Line:
    if not text.strip():
        return Line(BLANK, "", text, eol=eol)
    if text.lstrip().startswith("#"):
        return Line(COMMENT, "", text, eol=eol)
    # The Essentials compiler treats everything from a "#" on as a comment.
    m = _TRAILING_COMMENT.search(text)
    code, comment = (text[:m.start()], text[m.start():]) if m else (text, "")
    if m := _HEADER.match(code):
        return Line(HEADER, m[1], m[2], m[3] + comment, eol=eol)
    if m := _PROP.match(code):
        return Line(PROP, m[1] + m[2] + m[3], m[4], m[5] + comment, m[2], eol)
    m = _ROW.match(code)
    return Line(ROW, m[1], m[2], m[3] + comment, eol=eol)


def clean_value(value: str | None) -> str | None:
    """Normalise user input; None means 'not in the file'."""
    if value is None:
        return None
    value = re.sub(r"\s*[\r\n]+\s*", " ", value).strip()
    if "#" in value:
        raise PbsError("'#' starts a comment in PBS files, so it can't be used in a value.")
    return value or None


class Section:
    """One [ID] block, or one line of a list file. leading = comments just above it."""

    def __init__(self, header: Line, leading=(), body=()):
        self.header = header
        self.leading: list[Line] = list(leading)
        self.body: list[Line] = list(body)
        self.cache: dict = {}       # derived data; emptied whenever the section changes

    @property
    def id(self) -> str:
        return self.header.value

    def get(self, key: str, lo: int = 0, hi: int | None = None) -> str | None:
        for line in reversed(self.body[lo:hi]):     # the compiler keeps the last duplicate
            if line.kind == PROP and line.key == key:
                return line.value
        return None

    def keys(self) -> list[str]:
        return [ln.key for ln in self.body if ln.kind == PROP]

    def lines(self) -> list[Line]:
        return [*self.leading, self.header, *self.body]

    def set_header(self, value: str) -> None:
        self.header = replace(self.header, value=value)

    # ---- editing properties; lo and hi limit the change to part of the body ----
    def set(self, key: str, value: str | None, order=(), newline: str = "\n",
            lo: int = 0, hi: int | None = None, indent: str = "") -> None:
        """Set or (value None) remove a single-line property."""
        value = clean_value(value)
        hi = len(self.body) if hi is None else hi
        found = [i for i in range(lo, hi)
                 if self.body[i].kind == PROP and self.body[i].key == key]
        if value is None:
            for i in reversed(found):
                self._remove(i)
        elif found:
            self.body[found[-1]] = replace(self.body[found[-1]], value=value)
        else:
            pos, sibling = self._position(key, order, lo, hi)
            self.body.insert(pos, replace(_new_property(key, value, sibling, indent), eol=newline))
        self.fix_line_ends(newline)

    def set_lines(self, texts: list[str], test, render, build, key: str = "", order=(),
                  newline: str = "\n", lo: int = 0, hi: int | None = None) -> None:
        """Replace all lines passing test, touching only those that really differ.

        render(line) gives a line's text; build(text, old line or None, sibling) makes a line.
        """
        hi = len(self.body) if hi is None else hi
        texts = [t for t in map(clean_value, texts) if t]
        found = [i for i in range(lo, hi) if test(self.body[i])]
        old = [render(self.body[i]) for i in found]
        ops = SequenceMatcher(None, old, texts, autojunk=False).get_opcodes()
        for tag, a1, a2, b1, b2 in reversed(ops):
            if tag == "equal":
                continue
            same = min(a2 - a1, b2 - b1)
            for k in reversed(range(a1 + same, a2)):
                self._remove(found[k])
            if b2 - b1 > same:
                if found:
                    after = a1 + same - 1
                    pos = found[after] + 1 if after >= 0 else found[0]
                    sibling = self.body[found[max(after, 0)]]
                else:
                    pos, sibling = self._position(key, order, lo, hi)
                self.body[pos:pos] = [replace(build(t, None, sibling), eol=newline)
                                      for t in texts[b1 + same:b2]]
            for k in range(same):
                self.body[found[a1 + k]] = build(texts[b1 + k], self.body[found[a1 + k]], None)
        self.fix_line_ends(newline)

    def set_repeated(self, key: str, values: list[str], order=(), newline="\n",
                     lo=0, hi=None, indent="") -> None:
        """A property that is written once per line, e.g. Evolution."""
        self.set_lines(values, lambda ln: ln.kind == PROP and ln.key == key, lambda ln: ln.value,
                       lambda text, old, sibling: (replace(old, value=text) if old else
                                                   _new_property(key, text, sibling, indent)),
                       key, order, newline, lo, hi)

    def _remove(self, i: int) -> None:
        line = self.body[i]
        comment = line.suffix.strip()
        if comment:     # keep a trailing comment as a line of its own
            self.body[i] = Line(COMMENT, "", comment, eol=line.eol)
            return
        del self.body[i]
        if not line.eol:    # it was the last line of a file without final newline
            if i:
                self.body[i - 1] = replace(self.body[i - 1], eol="")
            else:
                self.header = replace(self.header, eol="")

    def _position(self, key, order, lo, hi) -> tuple[int, Line | None]:
        """Where a new property belongs, and a neighbour whose style to copy."""
        rank = {k: n for n, k in enumerate(order)}
        mine = rank.get(key, len(order))
        pos, sibling = None, None
        for i in range(lo, hi):
            line = self.body[i]
            if line.kind != PROP:
                continue
            if rank.get(line.key, len(order)) <= mine:
                pos, sibling = i + 1, line
            elif pos is None:
                pos, sibling = i, line
        return (lo if pos is None else pos), sibling

    def fix_line_ends(self, newline: str) -> None:
        """After an edit, only the very last line may lack a line break."""
        lines = [self.header, *self.body]
        missing = [i for i, ln in enumerate(lines) if not ln.eol]
        if missing and missing != [len(lines) - 1]:
            lines = [ln if ln.eol else replace(ln, eol=newline) for ln in lines]
            lines[-1] = replace(lines[-1], eol="")
            self.header, self.body = lines[0], lines[1:]

    def state(self):
        return self.header, tuple(self.leading), tuple(self.body)

    def restore(self, state) -> None:
        self.header, self.leading, self.body = state[0], list(state[1]), list(state[2])
        self.cache = {}


def _new_property(key: str, value: str, sibling: Line | None, indent: str) -> Line:
    prefix = f"{indent}{key} = "
    if sibling is not None and sibling.kind == PROP:    # copy indentation and "=" spacing
        before, after = sibling.prefix.split(sibling.key, 1)
        if after.strip() == "=":
            prefix = before + key + after
    return Line(PROP, prefix, value, "", key)


class PbsDocument:
    def __init__(self, records: bool = False):
        self.records = records      # True: a plain list where every line is an entry
        self.bom = False
        self.newline = "\r\n"
        self.preamble: list[Line] = []
        self.sections: list[Section] = []
        self.trailer: list[Line] = []

    # ---- reading -----------------------------------------------------------
    @classmethod
    def from_bytes(cls, data: bytes, records: bool = False) -> "PbsDocument":
        doc = cls(records)
        if data.startswith(BOM):
            doc.bom, data = True, data[len(BOM):]
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as e:
            line = data[:e.start].count(b"\n") + 1
            raise PbsError(f"Line {line} is not valid UTF-8. Re-save the file as UTF-8 first.") from e
        doc.newline = "\r\n" if "\r\n" in text or not text else "\n"
        pending: list[Line] = []
        for chunk in _LINE.findall(text):
            eol = "\r\n" if chunk.endswith("\r\n") else "\n" if chunk.endswith("\n") else ""
            line = parse_line(chunk[:len(chunk) - len(eol)], eol)
            if line.kind in (COMMENT, BLANK):
                pending.append(line)
            elif line.kind == (ROW if records else HEADER):
                doc._start_section(line, pending)
                pending = []
            else:
                target = doc.sections[-1].body if doc.sections else doc.preamble
                target.extend(pending)
                target.append(line)
                pending = []
        doc.trailer = pending
        return doc

    @classmethod
    def load(cls, path, records: bool = False) -> "PbsDocument":
        with open(path, "rb") as f:
            return cls.from_bytes(f.read(), records)

    def _start_section(self, header: Line, pending: list[Line]) -> None:
        seps = [i for i, ln in enumerate(pending) if ln.is_separator]
        if not self.sections:       # file intro stays put; only the last separator is the entry's
            cut = seps[-1] + self.records if seps else len(pending)
            self.preamble.extend(pending[:cut])
        elif self.records:
            cut = 0
        else:                       # comments above the separator belong to the previous section
            cut = seps[0] if seps else 0
            self.sections[-1].body.extend(pending[:cut])
        self.sections.append(Section(header, pending[cut:]))

    # ---- writing -----------------------------------------------------------
    def all_lines(self):
        yield from self.preamble
        for s in self.sections:
            yield from s.lines()
        yield from self.trailer

    def to_bytes(self) -> bytes:
        text = "".join(ln.text + ln.eol for ln in self.all_lines())
        return (BOM if self.bom else b"") + text.encode("utf-8")

    def save(self, path, backup: bool = True) -> None:
        """Write atomically; the previous version is kept as <file>.bak."""
        path = os.path.abspath(path)
        data = self.to_bytes()
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".pbs_", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            if os.path.exists(path):
                shutil.copymode(path, tmp)
                if backup:
                    shutil.copy2(path, path + ".bak")
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    # ---- structure edits ---------------------------------------------------
    def insert(self, index: int, new_id: str, body=()) -> Section:
        """Insert a new section so that it becomes sections[index]."""
        nl = self.newline
        if self.records:
            section = Section(Line(ROW, "", new_id, eol=nl))
        else:
            sep = next((s.leading[0].value for s in self.sections
                        if s.leading and s.leading[0].is_separator), DEFAULT_SEPARATOR)
            section = Section(Line(HEADER, "[", new_id, "]", eol=nl),
                              [Line(COMMENT, "", sep, eol=nl)],
                              [replace(ln, eol=ln.eol or nl) for ln in body])
        if index == len(self.sections):
            self._terminate_last_line()
        self.sections.insert(index, section)
        return section

    def _terminate_last_line(self) -> None:
        if self.sections:
            last = self.sections[-1]
            last.header = replace(last.header, eol=last.header.eol or self.newline)
            last.body = [replace(ln, eol=ln.eol or self.newline) for ln in last.body]
        self.preamble = [replace(ln, eol=ln.eol or self.newline) for ln in self.preamble]

    def remove(self, section: Section) -> None:
        """Remove a section but keep headings/notes written above it."""
        i = next(n for n, s in enumerate(self.sections) if s is section)
        del self.sections[i]
        keep = section.leading
        if self.records and keep and keep[-1].kind == COMMENT and not keep[-1].is_separator:
            keep = keep[:-1]        # in list files the comment directly above describes the line
        if all(ln.is_filler for ln in keep):
            return
        nxt = self.sections[i].leading if i < len(self.sections) else self.trailer
        rest = nxt[1:] if nxt and nxt[0].is_separator and keep[-1].is_separator else nxt
        nxt[:] = [*keep, *rest]

    def state(self):
        return (tuple(self.preamble), tuple(self.trailer),
                tuple((s, s.state()) for s in self.sections))

    def restore(self, state) -> None:
        self.preamble, self.trailer = list(state[0]), list(state[1])
        self.sections = [s for s, _ in state[2]]
        for s, st in state[2]:
            if s.state() != st:
                s.restore(st)
