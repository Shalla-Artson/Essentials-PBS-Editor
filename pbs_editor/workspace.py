"""All files of one PBS folder, opened together."""
from __future__ import annotations

import os
from pathlib import Path

from .document import PbsDocument, PbsError
from .game_scripts import GameInfo, find_game_root, read_game_info
from .references import References, base_kind
from .schema import SPECS
from .state import EditorState


class OpenFile:
    def __init__(self, path: Path, name: str, kind: str):
        self.path, self.name, self.spec = path, name, SPECS[kind]
        self.error = ""
        self.stamp = self.disk_stamp()
        try:
            doc = PbsDocument.load(path, self.spec.records)
        except (OSError, PbsError) as e:
            self.error, doc = str(e), PbsDocument(self.spec.records)
        self.state = EditorState(doc, self.spec)

    def disk_stamp(self):
        try:
            st = os.stat(self.path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    @property
    def changed_on_disk(self) -> bool:
        return self.disk_stamp() != self.stamp

    def save(self) -> None:
        self.state.doc.save(self.path)
        self.stamp = self.disk_stamp()
        self.state.undo_stack.setClean()
        self.state.end_merge()


class Workspace:
    def __init__(self, folder=None):
        self.folder = Path(folder) if folder else None
        self.files: list[OpenFile] = []
        self.game = GameInfo()
        if self.folder:
            self.game = read_game_info(find_game_root(self.folder))
            self._load()
        self.refs = References(self.files, self.game, self.folder)

    def _load(self) -> None:
        paths = sorted(self.folder.glob("*.txt"), key=lambda p: p.name.lower())
        self.files = [OpenFile(p, p.name, base_kind(p)) for p in paths]
        animations = self.folder / "Animations"
        for p in sorted(animations.rglob("*.txt"), key=lambda p: str(p).lower()):
            name = p.relative_to(animations).as_posix().removesuffix(".txt")
            self.files.append(OpenFile(p, name, "animations"))

    def kinds(self) -> dict[str, list[OpenFile]]:
        """Files grouped by kind, in tab order; the main file (items.txt) comes first."""
        groups = {k: [f for f in self.files if f.spec.kind == k] for k in SPECS}
        for k, files in groups.items():
            files.sort(key=lambda f: f.path.stem.lower() != k)
        return {k: files for k, files in groups.items() if files}

    def silence(self) -> None:
        """Before closing: undo stacks send signals even while they are being destroyed."""
        for f in self.files:
            f.state.undo_stack.blockSignals(True)

    def unsaved(self) -> list[OpenFile]:
        return [f for f in self.files if not f.state.undo_stack.isClean()]


def find_pbs_folder(folder) -> Path:
    """Accept either the PBS folder itself or the game's root folder."""
    folder = Path(folder)
    if not any(base_kind(p) != "other" for p in folder.glob("*.txt")):
        for sub in folder.iterdir():
            if sub.is_dir() and sub.name.lower() == "pbs":
                return sub
    return folder
