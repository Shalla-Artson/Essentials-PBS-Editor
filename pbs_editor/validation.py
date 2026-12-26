"""Checks that mirror what the v22 compiler rejects. Issues are reported, never 'fixed'."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .access import Part as BlockPart, Whole, block_labels, block_starts
from .document import COMMENT, HEADER, PROP, ROW, Section
from .references import References, scan_line, scan_value
from .schema import ID_RE, MACHINE_USES, Field, Spec, parse_bool, split_flags, split_values

ERROR, WARNING = "Error", "Warning"
MAX_LEVEL, IV_LIMIT, EV_LIMIT, EV_TOTAL = 100, 31, 252, 510
_NATURAL_GIFT = re.compile(r"^NaturalGift_(\w+?)_(\d+)$", re.I)
_OPPOSITE = {"N": "S", "S": "N", "E": "W", "W": "E"}


@dataclass(frozen=True, eq=False)
class Issue:
    severity: str
    section: Section | None
    key: str
    message: str


def check_part(part, refs: References | None) -> str:
    """Why the compiler would reject a single value, or ""."""
    text, code = part.text, part.code.lower()
    if code == "i" and not re.fullmatch(r"-?[0-9]+", text):
        return f"{text!r} is not a whole number."
    if code in "uv" and not re.fullmatch(r"[0-9]+", text):
        return f"{text!r} is not a whole number, 0 or higher."
    if code == "v" and int(text) == 0:
        return "The number must be higher than 0."
    if code == "f" and not re.fullmatch(r"-?[0-9]*\.?[0-9]*", text):
        return f"{text!r} is not a number."
    if code == "b" and parse_bool(text) is None:
        return f"{text!r} is not true or false."
    if code == "m" and not ID_RE.match(text):
        return f"{text!r} may only contain letters, digits and _, and can't start with a digit."
    if code == "y" and text.isdecimal():
        return ""       # numbers are allowed here; items are checked separately
    known = refs.known(part.ref) if refs else None
    if known is not None and text not in known:
        where = {"@": "a known", "=": "a valid"}.get(part.ref[0], "defined in")
        what = part.ref[1:] if part.ref[0] in "@=" else f"{part.ref}.txt"
        return f"{text!r} is not {where} {what}."
    return ""


def id_key(spec: Spec, id_: str):
    """Sections with equal keys clash: 005 = 5 and PIKACHU = PIKACHU,0."""
    parts = [int(t) if t.isdecimal() and spec.id_field.parts[min(i, len(spec.id_field.parts) - 1)]
             in "uUvV" else t for i, t in enumerate(split_values(id_))]
    if len(spec.id_field.parts) > 1:
        parts += [0] * (len(spec.id_field.parts) - len(parts))
    return tuple(parts)


def check_id(spec: Spec, id_: str, refs: References | None) -> list[str]:
    if spec.kind == "phone" and id_.lower() == "default":
        return []
    if not id_:
        return ["The ID is empty."]
    from .game_scripts import GameInfo
    parts, missing = scan_value(spec.id_field, id_, refs.game if refs else GameInfo())
    out = [f"{m} is missing from the ID." for m in missing]
    for p in parts:
        if refs is None and p.ref:
            continue
        if message := check_part(p, refs):
            out.append(message)
    return out


def validate_file(file, refs: References) -> list[Issue]:
    spec, doc = file.spec, file.state.doc
    issues: list[Issue] = []
    if file.error:
        return [Issue(ERROR, None, "", file.error)]
    if spec.kind != "other":
        for line in doc.preamble:
            if line.kind not in (COMMENT, "blank"):
                issues.append(Issue(ERROR, None, "", "Unexpected text before the first entry: "
                                                     + line.text.strip()))
    if spec.unique:
        counts = Counter(id_key(spec, s.id) for s in doc.sections)
        elsewhere = {id_key(spec, s.id): f.name for f in refs.files
                     if f is not file and f.spec is spec and spec.kind != "animations"
                     for s in f.state.doc.sections}
        for s in doc.sections:
            key = id_key(spec, s.id)
            if counts[key] > 1:
                issues.append(Issue(ERROR, s, "ID", f"{s.id} is defined more than once in this file."))
            if key in elsewhere:
                issues.append(Issue(ERROR, s, "ID", f"{s.id} is also defined in {elsewhere[key]}."))
    stamp = (refs.version, file.path)
    for s in doc.sections:
        cached = s.cache.get("issues")
        if not cached or cached[0] != stamp:
            found: list[Issue] = []
            _check_section(spec, s, refs, file,
                           lambda sev, key, msg, s=s, found=found: found.append(Issue(sev, s, key, msg)))
            cached = s.cache["issues"] = (stamp, found)
        issues += cached[1]
    if spec.kind == "metadata":
        ids = {id_key(spec, s.id) for f in refs.files if f.spec is spec for s in f.state.doc.sections}
        for needed, what in ((0, "[0] (global settings)"), (1, "[1] (player character 1)")):
            if (needed,) not in ids:
                issues.append(Issue(ERROR, None, "", f"Section {what} is required."))
    return issues


def _check_section(spec, s, refs, file, add) -> None:
    if spec.strict_comments:
        for line in s.lines():
            if line.kind == COMMENT and line.value[0] != "#":
                add(ERROR, "", "Comment has a space before the #, which the compiler rejects: "
                    + line.value.strip())
    if spec.kind == "other":
        return
    if spec.records:
        _check_scans(scan_line(spec, s.header, refs.game), refs, add,
                     " The game will leave it out." if spec.kind == "facility_pokemon" else "",
                     WARNING if spec.kind == "facility_pokemon" else ERROR)
        if len(split_values(s.id, spec.separator)) > len(spec.fields):
            add(ERROR, "", f"The line has more than {len(spec.fields)} values.")
    else:
        for message in check_id(spec, s.id, refs):
            add(ERROR, "ID", message)
        _check_body(spec, s, refs, add)
    if check := _CHECKS.get(spec.kind):
        check(spec, s, refs, add, file)


def _check_scans(scans, refs, add, where, severity=ERROR) -> None:
    for field, parts, missing in scans:
        for m in missing:
            add(ERROR, field.name, (f"{field.name} is missing: {m}." if m != field.name
                                    else f"{field.name} is empty.") + where)
        for p in parts:
            if message := check_part(p, refs):
                add(severity, field.name, message + where)


def _check_body(spec, s, refs, add) -> None:
    where, in_block, seen = "", False, Counter()
    sub_names = {f.name for f in spec.block.fields} if spec.block else set()
    for line in s.body:
        if line.kind not in (PROP, ROW):
            continue
        if spec.block and spec.block.is_start(line):
            in_block, where, seen = True, f" ({line.value.strip('<>')})", Counter()
        field = spec.field_for(line)
        if field is None:
            if line.kind == ROW:
                add(ERROR, "", f"Line is not understood: {line.value}")
            else:
                add(WARNING, line.key, f"Unknown property {line.key}. The game ignores it; "
                                       "it is kept as it is.")
            continue
        if not in_block and (field.name in sub_names or (spec.block and field.rows)
                             or (spec.block and line.key and field.multi and field.name not in spec.order)):
            add(ERROR, field.name, f"{field.name} must come after a {spec.block.header.name} line.")
        if field.when and field.when != ("global" if s.id.strip("0") == "" else "player"):
            add(WARNING, field.name, f"{field.name} has no effect in this section.")
        if line.kind == PROP and not field.multi and not (spec.block and field is spec.block.header):
            seen[field.name] += 1
            if seen[field.name] == 2:
                add(WARNING, field.name, f"{field.name} appears more than once; only the last is used."
                    + where)
        _check_scans(scan_line(spec, line, refs.game), refs, add, where)
        if field.code == "s" and "," in line.value and len(split_values(line.value)) > 1 \
                and not (spec.block and field is spec.block.header):
            add(WARNING, field.name, f"The game only uses {field.name} up to the comma. To keep it all, "
                                     'put "double quotes" around it (they will show in the game).'
                + where)


# ---- rules for particular files -----------------------------------------------
def _check_items(spec, s, refs, add, file):
    pocket = s.get("Pocket")
    if not pocket:
        add(ERROR, "Pocket", "Item has no Pocket. v22 has no default one, so set it.")
    elif pocket.isdecimal() and pocket not in refs.options("@BagPocket"):
        add(WARNING, "Pocket", f"Pocket {pocket} is an old-style number. v22 reads it as a position "
                               "in its new pocket order, so pick a pocket by name.")
    if not s.get("Name"):
        add(WARNING, "Name", "Item has no Name.")
    machine = s.get("FieldUse") in MACHINE_USES
    if machine and not s.get("Move"):
        add(ERROR, "Move", f"{s.get('FieldUse')} has no Move.")
    elif s.get("Move") and not machine:
        add(WARNING, "FieldUse", "Move is set, but FieldUse isn't TM, HM or TR.")
    types = refs.entries("types")
    for flag in split_flags(s.get("Flags")):
        m = _NATURAL_GIFT.match(flag)
        if m and types and m[1].upper() not in {t.upper() for t in types}:
            add(WARNING, "Flags", f"{flag}: type {m[1]} is not in types.txt.")


def _number(text: str | None, default: int = 0) -> int:
    return int(text) if text and re.fullmatch(r"-?[0-9]+", text) else default


def _check_moves(spec, s, refs, add, file):
    status, power = (s.get("Category") or "Status") == "Status", _number(s.get("Power"))
    if status and power:
        add(ERROR, "Power", "A Status move can't have Power.")
    elif not status and not power:
        add(WARNING, "Power", "Physical and Special moves need Power; the game will turn this into "
                              "a Status move.")


def _check_ball(value, add, key, refs, where=""):
    if value and value in refs.entries("items") and not refs.is_ball(value):
        add(ERROR, key, f"{value} isn't a Poké Ball (it has no PokeBall flag).{where}")


def _check_trainer_types(spec, s, refs, add, file):
    _check_ball(s.get("PokeBall"), add, "PokeBall", refs)


def _check_trainers(spec, s, refs, add, file):
    labels, fields = block_labels(s, spec), {f.name: f for f in spec.block.fields}
    if not labels:
        add(ERROR, "Pokemon", "Trainer has no Pokémon.")
    for n, label in enumerate(labels):
        where, mon = f" ({label})", BlockPart(s, spec, n)
        level = (split_values(label) + ["", ""])[1]
        if _number(level) > MAX_LEVEL:
            add(ERROR, "Pokemon", f"Level can't be higher than {MAX_LEVEL}.{where}")
        for key, limit in (("IV", IV_LIMIT), ("EV", EV_LIMIT)):
            values = [_number(v) for v in split_values(mon.get(fields[key]))]
            if any(v > limit for v in values):
                add(ERROR, key, f"{key} can't be higher than {limit}.{where}")
            if key == "EV" and values:
                total = sum(values) + values[0] * (6 - len(values))
                if total > EV_TOTAL:
                    add(ERROR, key, f"EVs add up to {total}; the limit is {EV_TOTAL}.{where}")
        if _number(mon.get(fields["Happiness"])) > 255:
            add(ERROR, "Happiness", f"Happiness can't be higher than 255.{where}")
        _check_ball(mon.get(fields["Ball"]), add, "Ball", refs, where)


def _check_encounters(spec, s, refs, add, file):
    seen = Counter()
    for line in s.body:
        if line.kind != ROW:
            continue
        values = split_values(line.value)
        if spec.block.is_start(line):
            seen[values[0]] += 1
            if seen[values[0]] == 2:
                add(ERROR, "Type", f"{values[0]} is listed twice; the game only keeps the last one.")
        elif len(values) >= 3:
            low, high = _number(values[2]), _number(values[-1])
            if low > high:
                add(ERROR, "Slots", f"Minimum level is above the maximum: {line.value}")
            if max(low, high) > MAX_LEVEL:
                add(ERROR, "Slots", f"Level can't be higher than {MAX_LEVEL}: {line.value}")


def _check_connections(spec, s, refs, add, file):
    values = split_values(s.id)
    if len(values) == 6 and _OPPOSITE.get(values[1][:1]) != values[4][:1]:
        add(ERROR, "Side 2", f"Side 2 must be opposite to Side 1 ({values[1]} - {values[4]}).")


def _check_dexes(spec, s, refs, add, file):
    counts = Counter(t for ln in s.body if ln.kind == ROW for t in split_values(ln.value))
    for species, n in counts.items():
        if n > 1:
            add(ERROR, "Species", f"{species} is listed {n} times in this Dex.")


def _check_metadata(spec, s, refs, add, file):
    if s.id.strip("0") == "" and not s.get("Home"):
        add(ERROR, "Home", "Home is required in section 0.")


def _check_facility_trainers(spec, s, refs, add, file):
    size = refs.facility_pokemon.get(file.path.name)
    numbers = [_number(v) for v in split_values(s.get("PokemonNos"))]
    if size is not None and numbers and max(numbers) >= size:
        add(ERROR, "PokemonNos", f"{max(numbers)} is too high; the Pokémon file ends at {size - 1}.")


def _check_animations(spec, s, refs, add, file):
    names = Counter(label.strip() for label in block_labels(s, spec))
    for name in ("User", "Target", "SE"):
        if names[name] > 1:
            add(ERROR, "Particle", f"There can be only one {name} particle.")
    for name in ("User", "Target"):
        if names[name] and parse_bool(s.get(f"No{name}")):
            add(ERROR, f"No{name}", f"There is a {name} particle, but No{name} is true.")


_CHECKS = {
    "items": _check_items, "moves": _check_moves, "trainer_types": _check_trainer_types,
    "trainers": _check_trainers, "encounters": _check_encounters,
    "map_connections": _check_connections, "regional_dexes": _check_dexes,
    "metadata": _check_metadata, "facility_trainers": _check_facility_trainers,
    "animations": _check_animations,
}
