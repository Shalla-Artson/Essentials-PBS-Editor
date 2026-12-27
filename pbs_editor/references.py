"""Links between PBS files: dropdown contents, "used by" lists and renaming."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .document import Line, Section
from .game_scripts import GameInfo
from .help_data import FLAG_HELP
from .schema import (CHOICES, IGNORED, NUMBERED_POCKETS, SPECS, Field, Spec, spans, split_flags,
                     split_values)

# Files whose sections define IDs that other files refer to.
ID_KINDS = ("items", "moves", "pokemon", "abilities", "types", "trainer_types")
_EVO_REFS = {"Item": "items", "Move": "moves", "Type": "types", "Species": "pokemon",
             "Ability": "abilities"}
_BASES = sorted((*(k for k in SPECS if not k.startswith("facility_") and k != "other"), *IGNORED),
                key=len, reverse=True)      # longest first: pokemon_forms_X isn't pokemon_X


def base_kind(path) -> str:
    """Which spec a file in the PBS folder uses, going by its name (or one of schema.IGNORED)."""
    stem = Path(path).stem.lower()
    for base in _BASES:
        if stem == base or stem.startswith(base + "_"):
            return base
    if re.search(r"_trainers(_\w+)?$", stem):
        return "facility_trainers"
    if re.search(r"_(pkmn|pokemon)(_\w+)?$", stem):
        return "facility_pokemon"
    return "other"


# ---- reading values the way the compiler does ---------------------------------
@dataclass(frozen=True)
class Part:
    start: int          # position within the line's value
    end: int
    text: str
    code: str
    ref: str | None
    index: int          # which part of the schema code


def scan_value(field: Field, value: str, game: GameInfo, offset: int = 0):
    """Split a value into typed parts. Returns (parts, labels of missing required parts)."""
    codes, n = field.parts, len(field.parts)
    if codes == "q" and not field.repeat:
        return [], []
    found = spans(value)
    parts, missing = [], []
    needed = n if not field.repeat else max(1, -(-len(found) // n)) * n
    for j in range(needed):
        k = j % n
        code, ref = codes[k], field.ref(k)
        start, end, text = found[j] if j < len(found) else (len(value), len(value), "")
        if ref == "evo":
            method = found[j - 1][2] if j <= len(found) else ""
            kind = game.evolution_parameters.get(method, "")
            ref = _EVO_REFS.get(kind)
            code = "e" if ref else "u" if kind == "Integer" else "x" if kind else "S"
        if not text and code.islower() and code not in "sq":
            missing.append(field.label(k))
        elif text:
            parts.append(Part(start + offset, end + offset, text, code, ref, k))
    return parts, missing


def scan_line(spec: Spec, line: Line, game: GameInfo):
    """[(field, parts, missing)] for one body line, or for a line of a list file."""
    if spec.records:
        out = []
        for i, field in enumerate(spec.fields):
            found = spans(line.value, spec.separator)
            start, _, text = found[i] if i < len(found) else (len(line.value), 0, "")
            out.append((field, *scan_value(field, text, game, start)))
        return out
    field = spec.field_for(line)
    if field is None:
        return []
    return [(field, *scan_value(field, line.value, game))]


def _base_species(id_: str) -> str:
    """SHELLOS_1 means form 1 of SHELLOS."""
    return re.sub(r"_\d+$", "", id_)


# ---- per-section facts, cached on the section ---------------------------------
@dataclass
class SectionInfo:
    name: str
    uses: dict[tuple[str, str], list[str]]      # (kind, ID) -> properties that mention it


def section_info(section: Section, spec: Spec, game: GameInfo) -> SectionInfo:
    if info := section.cache.get("info"):
        return info
    uses: dict = defaultdict(list)

    def collect(parts, label):
        for p in parts:
            if p.ref in ID_KINDS:
                id_ = _base_species(p.text) if p.ref == "pokemon" else p.text
                if label not in uses[p.ref, id_]:
                    uses[p.ref, id_].append(label)

    if spec.records:
        for field, parts, _ in scan_line(spec, section.header, game):
            collect(parts, field.name)
    else:
        collect(scan_value(spec.id_field, section.id, game)[0], "")
        for line in section.body:
            for field, parts, _ in scan_line(spec, line, game):
                collect(parts, field.name)
    info = section.cache["info"] = SectionInfo(section.get("Name") or "", dict(uses))
    return info


def replace_refs(section: Section, spec: Spec, game: GameInfo, kind: str, old: str, new: str) -> bool:
    """Change every mention of one ID in a section. Everything else stays as it was."""
    def fixed(line: Line, scans) -> Line:
        value = line.value
        for p in sorted((p for _, parts, _ in scans for p in parts), key=lambda p: -p.start):
            if p.ref == kind and (p.text == old or (kind == "pokemon" and p.text != _base_species(p.text)
                                                    and _base_species(p.text) == old)):
                value = value[:p.start] + new + p.text[len(old):] + value[p.end:]
        return line if value == line.value else Line(line.kind, line.prefix, value, line.suffix,
                                                     line.key, line.eol)
    before = section.state()
    if spec.records:
        section.header = fixed(section.header, scan_line(spec, section.header, game))
    else:
        section.header = fixed(section.header,
                               [(spec.id_field, *scan_value(spec.id_field, section.id, game))])
        section.body = [fixed(ln, scan_line(spec, ln, game)) for ln in section.body]
    return section.state() != before


class References:
    """What the open files currently contain, including unsaved edits."""

    def __init__(self, files, game: GameInfo, folder: Path | None = None):
        self.files, self.game, self.folder = files, game, folder
        self.version = 0            # goes up when IDs, names or facility lists change
        self._entries: dict[str, dict[str, str]] = {}
        self._options: dict[str, dict[str, str]] = {}
        self._seen: dict = {}
        self._balls: set[str] = set()
        self._forms: dict[str, str] = {}
        self.facility_pokemon: dict[str, int] = {}      # trainers file -> number of Pokemon
        self.refresh()

    def refresh(self) -> bool:
        """Call after edits. Returns whether dropdowns and checks need updating."""
        changed = {f.spec.kind for f in self.files if self._seen.get(f.path) != f.state.revision}
        if not changed and self.version:
            return False
        self._seen = {f.path: f.state.revision for f in self.files}
        before = (dict(self._entries), self._balls, self.facility_pokemon, self._forms)
        for kind in changed & {*ID_KINDS, "map_metadata"}:
            self._entries[kind] = {s.id: section_info(s, f.spec, self.game).name
                                   for f in self.files if f.spec.kind == kind
                                   for s in f.state.doc.sections}
        if changed & {"pokemon", "pokemon_forms"}:
            self._forms = {f"{sp}_{n}": s.get("FormName") or f"form {n}" for f in self.files
                           if f.spec.kind == "pokemon_forms" for s in f.state.doc.sections
                           for sp, n in [(split_values(s.id) + ["", ""])[:2]]}
        if "items" in changed:
            self._balls = {s.id for f in self.files if f.spec.kind == "items"
                           for s in f.state.doc.sections
                           if "ball" in (flags := (s.get("Flags") or "").lower())
                           and {"pokeball", "snagball"} & set(split_flags(flags))}
        if changed & {"battle_facility_lists", "facility_pokemon"}:
            sizes = {f.path.name: len(f.state.doc.sections) for f in self.files
                     if f.spec.kind == "facility_pokemon"}
            self.facility_pokemon = {
                s.get("Trainers"): sizes[s.get("Pokemon")] for f in self.files
                if f.spec.kind == "battle_facility_lists" for s in f.state.doc.sections
                if s.get("Pokemon") in sizes}
        if before == (self._entries, self._balls, self.facility_pokemon, self._forms) and self.version:
            return False
        self._options.clear()
        self.version += 1
        return True

    # ---- dropdown contents ---------------------------------------------------
    def entries(self, kind: str) -> dict[str, str]:
        return self._entries.get(kind, {})

    def options(self, ref: str | None) -> dict[str, str]:
        """ID -> name for everything that can be chosen."""
        if not ref or ref == "evo":
            return {}
        if ref not in self._options:
            self._options[ref] = self._find_options(ref)
        return self._options[ref]

    def _find_options(self, ref: str) -> dict[str, str]:
        if ref.startswith("="):
            return {v: "" for v in CHOICES[ref[1:]][0]}
        if ref == "@BagPocket":
            return self._pockets()
        if ref.startswith("@"):
            return {i: ("" if n.replace(" ", "") == i else n)
                    for i, n in self.game.registry.get(ref[1:], {}).items()}
        if ref == "map":
            return {str(int(i)): n for i, n in self.entries("map_metadata").items() if i.isdecimal()}
        if ref == "functions":
            used = self._used("moves", "FunctionCode")
            return {c: "" for c in sorted(self.game.function_codes | used)}
        if ref.startswith("file:"):
            return self._game_files(ref[5:])
        if ref == "pokemon":
            return {**self.entries(ref), **self._forms}
        return self.entries(ref)

    def _game_files(self, where: str) -> dict[str, str]:
        if where == "PBS":
            return {f.path.name: "" for f in self.files if f.spec.kind.startswith("facility_")}
        folder = self.game.root / where if self.game.root else None
        if not folder or not folder.is_dir():
            return {}
        return {str(p.relative_to(folder).with_suffix("")).replace("\\", "/"): ""
                for p in sorted(folder.rglob("*")) if p.is_file()}

    def _used(self, kind: str, key: str) -> set[str]:
        return {v for f in self.files if f.spec.kind == kind for s in f.state.doc.sections
                if (v := s.get(key))}

    def _pockets(self) -> dict[str, str]:
        used = self._used("items", "Pocket")
        if used and not self.game.from_scripts and all(p.isdecimal() for p in used):
            return {str(i): n for i, n in enumerate(NUMBERED_POCKETS, 1)}
        return dict(self.game.pockets)

    def flags(self, kind: str) -> list[str]:
        used = {flag for f in self.files if f.spec.kind == kind for s in f.state.doc.sections
                for flag in split_flags(s.get("Flags"))}
        built_in = {f for f in FLAG_HELP.get(kind, {}) if not f.endswith("_N")}
        return sorted(used | built_in, key=str.lower)

    # ---- checks --------------------------------------------------------------
    def known(self, ref: str | None) -> dict | set | None:
        """Values the compiler accepts, or None if that can't be told."""
        if not ref or ref in ("map", "functions", "evo") or ref.startswith("file:"):
            return None
        if ref.startswith("="):
            return {*CHOICES[ref[1:]][0], *CHOICES[ref[1:]][1]}
        return self.options(ref) or None

    def is_ball(self, item: str) -> bool:
        return item in self._balls

    def uses(self, kind: str, id_: str) -> list[tuple[object, Section, list[str]]]:
        """(file, section, properties) for every section that mentions an ID."""
        if kind not in ID_KINDS:
            return []
        return [(f, s, found) for f in self.files for s in f.state.doc.sections
                if (found := section_info(s, f.spec, self.game).uses.get((kind, id_)))]

    def describe_uses(self, kind: str, id_: str) -> list[str]:
        out, counts = [], defaultdict(int)
        for f, s, found in self.uses(kind, id_):
            if f.spec.records:
                counts[f.name] += 1
            else:
                out.append(f"{f.name} [{s.id}] {', '.join(p for p in found if p)}".rstrip())
        return out + [f"{name} ({n} lines)" for name, n in counts.items()]
