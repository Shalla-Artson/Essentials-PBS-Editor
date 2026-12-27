"""Builds the text of the ? help: a legend of everything that can be used on a tab."""
from __future__ import annotations

import re
from html import escape

from .help_data import FLAG_HELP, INTRO, MEANINGS, NOTES
from .references import References
from .schema import CHOICES, FLAGS, SPECS, Field, Spec

_CODES = {"i": "whole number", "u": "number, 0 or higher", "v": "number, 1 or higher",
          "f": "decimal number", "b": "true or false", "m": "ID"}
_IDS = {"items": "item", "moves": "move", "pokemon": "species", "abilities": "ability", "types": "type",
        "trainer_types": "trainer type", "map": "map number", "functions": "function code"}
_PARAMETERS = {"Integer": "number", "String": "text", "": "none"}


def _value(field: Field) -> str:
    """What can be filled in, in words."""
    if field.kind == FLAGS:
        return "flags, see below"
    if len(field.parts) > 1:
        labels = [field.label(i) if c.islower() else f"[{field.label(i)}]"
                  for i, c in enumerate(field.parts)]
        text = ", ".join(labels)
    elif ref := field.ref(0):
        if ref.startswith("="):
            text = " / ".join(CHOICES[ref[1:]][0])
        elif ref.startswith("@"):
            text = "choice, see below"
        elif ref.startswith("file:"):
            text = f"file in {ref[5:]}"
        else:
            text = _IDS[ref]
    else:
        text = _CODES.get(field.parts.lower(), "text")
    if field.multi:
        return f"{text} (several lines)"
    return f"{text} (list)" if field.repeat else text


def _table(headers, rows) -> str:
    head = "".join(f'<th align="left">{h}</th>' for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return (f'<table width="100%" border="1" cellspacing="0" cellpadding="3" '
            f'style="border-collapse: collapse; border-color: gray"><tr>{head}</tr>{body}</table>')


def _properties(fields) -> str:
    return _table(("Property", "Value", "What it does"), [
        (f"<b>{escape(f.name)}</b>", escape(_value(f)),
         escape(f.tip) + (f" <i>Default: {escape(f.default)}.</i>" if f.default else ""))
        for f in fields])


def _flags(spec: Spec, refs: References) -> str:
    known = FLAG_HELP.get(spec.kind, {})
    patterns = [re.compile(re.sub("_(N|TYPE)", r"_\\w+", name) + "$", re.I) for name in known]
    others = [f for f in refs.flags(spec.kind) if not any(p.match(f) for p in patterns)]
    out = "<h3>Flags</h3>"
    if known:
        out += _table(("Flag", "Meaning"), [(f"<b>{n}</b>", escape(t)) for n, t in known.items()])
    else:
        out += "<p>The game has no flags of its own for these.</p>"
    if others:
        more = f" and {len(others) - 40} more" if len(others) > 40 else ""
        out += ("<p>Also in your files: " + escape(", ".join(others[:40])) + more + ". Standard v22 scripts "
                "don't use these; plugins or your own scripts may.</p>")
    else:
        out += "<p>You can make up your own flags for use in scripts.</p>"
    return out


def _choices(field: Field, name: str, refs: References) -> str:
    """The IDs a property can have, with what they mean."""
    options, meanings = refs.options("@" + name), MEANINGS.get(name, {})
    rows, others = [], []
    for id_, title in options.items():
        if name == "Stat" and id_ in ("ACCURACY", "EVASION"):
            continue        # they have no EVs
        if id_ not in meanings:
            others.append(f"{id_} ({title})" if title and title.lower() != id_.lower() else id_)
        elif name == "Evolution":
            kind = refs.game.evolution_parameters.get(id_, "")
            rows.append((f"<b>{id_}</b>", _PARAMETERS.get(kind, kind.lower()), escape(meanings[id_])))
        else:
            rows.append((f"<b>{id_}</b>", escape(meanings[id_])))
    heading = "Evolution methods" if name == "Evolution" else field.name
    out = f"<h3>{escape(heading)}</h3>"
    if rows:
        out += _table(("Method", "Parameter", "Evolves when it...") if name == "Evolution"
                      else ("Value", "Meaning"), rows)
    if others:
        out += f"<p>{'Others: ' if rows else ''}{escape(', '.join(others))}</p>"
    return out


def help_html(kind: str, refs: References) -> str:
    spec = SPECS[kind]
    out = [f"<h2>{escape(spec.title)}</h2><p>{escape(INTRO[kind])}</p>"]
    if not spec.records:
        out.append(f"<p><b>ID:</b> {escape(spec.id_hint)}</p>")
    if NOTES[kind]:
        out.append("<h3>Good to know</h3><ul>" + "".join(f"<li>{escape(n)}</li>" for n in NOTES[kind])
                   + "</ul>")
    if spec.fields:
        out.append("<h3>Properties</h3>" + _properties(spec.fields))
    fields = list(spec.fields)
    if spec.block:
        block = [spec.block.header, *spec.block.fields]
        out.append(f"<h3>{escape(spec.block.title)}</h3>" + _properties(block))
        fields += block
    if any(f.kind == FLAGS for f in fields):
        out.append(_flags(spec, refs))
    done = set()
    for f in fields:
        for ref in f.refs:
            if ref and ref.startswith("@") and ref not in done:
                done.add(ref)
                out.append(_choices(f, ref[1:], refs))
    if kind != "other":
        out.append("<h3>In every file</h3><ul><li># starts a comment, so it can't be used in a text.</li>"
                   "<li>A default is what the game uses if you leave the property out.</li>"
                   "<li>Check boxes have three states: on, off, and a filled box for \"use the default\"."
                   "</li></ul>")
    return "".join(out)
