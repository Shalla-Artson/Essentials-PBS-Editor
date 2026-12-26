"""Reads lists of IDs from the game's own Ruby scripts (strictly read-only).

Looks in Data/Scripts.rxdata, extracted scripts in Data/Scripts/ and Plugins/, so
things added by plugins (evolution methods, targets, pockets...) show up in the
dropdowns too. Whatever can't be read falls back to stock v22 values.
"""
from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path

_ZLIB_HEADER = re.compile(rb"\x78[\x01\x5e\x9c\xda]")
_REGISTER = re.compile(r"^\s*GameData::(\w+)\.register\s*\(\s*\{", re.M)
_ID = re.compile(r"(?::id\s*=>|\bid:)\s*:(\w+)")
_NAME = re.compile(r"(?::(?:real_)?name\s*=>|\b(?:real_)?name:)\s*(?:_INTL\(\s*)?\"([^\"]*)\"")
_PARENT = re.compile(r"(?::parent_pocket\s*=>|\bparent_pocket:)\s*:(\w+)")
_PARAMETER = re.compile(r"(?::parameter\s*=>|\bparameter:)\s*:?(\w+)")
_FUNCTION = re.compile(r"^\s*class Battle::Move::(\w+)", re.M)
_DIVISOR = re.compile(r"^\s*ITEM_SELL_PRICE_DIVISOR\s*=\s*(\d+)\s*(?:#.*)?$", re.M)
_DIVISOR_BY_GEN = re.compile(r"^\s*ITEM_SELL_PRICE_DIVISOR\s*=\s*\(?\s*MECHANICS_GENERATION\s*>=\s*(\d+)"
                             r"\s*\)?\s*\?\s*(\d+)\s*:\s*(\d+)", re.M)
_GENERATION = re.compile(r"^\s*MECHANICS_GENERATION\s*=\s*(\d+)", re.M)
_COMMENT_LINE = re.compile(r"^\s*#.*$", re.M)


@dataclass
class GameInfo:
    registry: dict[str, dict[str, str]] = field(default_factory=dict)   # class -> {ID: name}
    evolution_parameters: dict[str, str] = field(default_factory=dict)
    function_codes: set[str] = field(default_factory=set)
    sell_divisor: int | None = None
    root: Path | None = None
    from_scripts: bool = False

    @property
    def pockets(self) -> dict[str, str]:
        return self.registry.get("BagPocket", {})


def _rxdata_scripts(data: bytes):
    """Yield the zlib-compressed scripts inside a Scripts.rxdata file."""
    pos = 0
    while m := _ZLIB_HEADER.search(data, pos):
        stream = zlib.decompressobj()
        try:
            text = stream.decompress(data[m.start():])
        except zlib.error:
            pos = m.start() + 1
            continue
        if not stream.eof:
            pos = m.start() + 1
            continue
        pos = len(data) - len(stream.unused_data)
        yield text.decode("utf-8", "replace")


def _sources(root: Path):
    rxdata = root / "Data" / "Scripts.rxdata"
    if rxdata.is_file():
        yield from _rxdata_scripts(rxdata.read_bytes())
    for folder in (root / "Data" / "Scripts", root / "Plugins"):
        for path in sorted(folder.rglob("*.rb")):
            yield path.read_text("utf-8", "replace")


def read_registry(texts):
    """Find GameData::X.register({:id => :Y, ...}) calls. Returns (registry, evolution params)."""
    registry: dict[str, dict[str, str]] = {}
    parameters: dict[str, str] = {}
    for text in texts:
        if ".register" not in text:
            continue
        text = _COMMENT_LINE.sub("", text)
        starts = list(_REGISTER.finditer(text))
        for m, following in zip(starts, [*starts[1:], None]):
            chunk = text[m.end():following.start() if following else m.end() + 3000]
            if not (id_ := _ID.search(chunk)):
                continue
            name, parent = _NAME.search(chunk), _PARENT.search(chunk)
            registry.setdefault(m[1], {})[id_[1]] = (
                name[1] if name else f"in {parent[1]}" if parent else "")
            if m[1] == "Evolution":
                p = _PARAMETER.search(chunk)
                parameters[id_[1]] = p[1] if p and p[1] != "nil" else ""
    return registry, parameters


def find_game_root(pbs_folder) -> Path | None:
    """The folder that holds Data/Scripts.rxdata; also works from PBS/Gen 5 backup."""
    for folder in list(Path(pbs_folder).resolve().parents)[:3]:
        if (folder / "Data" / "Scripts.rxdata").is_file() or (folder / "Data" / "Scripts").is_dir():
            return folder
    return None


def read_game_info(root) -> GameInfo:
    from .builtin_data import EVOLUTION_PARAMETERS, REGISTRY

    info = GameInfo(root=Path(root) if root else None)
    texts = []
    if root:
        try:
            texts = list(_sources(Path(root)))
        except OSError:
            pass        # unreadable scripts only cost us accurate dropdowns
    registry, parameters = read_registry(texts)
    info.from_scripts = bool(registry)
    info.registry = {**REGISTRY, **registry}
    info.evolution_parameters = {**EVOLUTION_PARAMETERS, **parameters}
    for text in texts:
        info.function_codes.update(_FUNCTION.findall(text))
        if "ITEM_SELL_PRICE_DIVISOR" not in text:
            continue
        if m := _DIVISOR.search(text):
            info.sell_divisor = int(m[1]) or None
        elif (m := _DIVISOR_BY_GEN.search(text)) and (gen := _GENERATION.search(text)):
            info.sell_divisor = int(m[2] if int(gen[1]) >= int(m[1]) else m[3]) or None
    return info
