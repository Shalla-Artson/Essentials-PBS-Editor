import os
import shutil
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PyQt6.QtGui import QCursor, QEnterEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox

from pbs_editor.ui.main_window import MainWindow
from pbs_editor.ui.widgets import ChoiceCombo, FlagsDialog, ListDialog

SAMPLE = Path(__file__).parent.parent / "sample_pbs"
SB = QMessageBox.StandardButton
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture(scope="session")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    shutil.copytree(SAMPLE, tmp_path / "PBS")
    for name in ("question", "warning", "information", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: SB.Discard)
    w = MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    w.show()
    w.activateWindow()
    assert QTest.qWaitForWindowActive(w)
    assert w.open_folder(tmp_path)      # the game folder: finds PBS itself
    yield w
    w.close()


def sec(p, id_):
    return next(s for s in p.state.doc.sections if s.id == id_)


def cell(p, id_, col):
    return p.proxy.mapFromSource(p.model.index(p.model.row_of(sec(p, id_)), p.model.titles().index(col)))


def raw(p):
    return p.state.doc.to_bytes()


def type_into(widget, text):
    widget.setFocus()
    widget.selectAll()
    QTest.keyClicks(widget, text)


# ---- tabs, opening and saving -----------------------------------------------------------
def test_tabs(win):
    titles = [win.tabs.tabText(i) for i in range(win.tabs.count())]
    assert titles == ["Items", "Moves", "Pokémon", "Pokémon forms", "Types", "Trainers", "Trainer types",
                      "Encounters", "Berry plants", "Regional Dexes"]
    before = {p: p.read_bytes() for p in win.workspace.folder.rglob("*.txt")}
    for kind in win.workspace.kinds():
        page = win.show_kind(kind)
        assert page.spec.kind == kind and page.issues == []
        for s in page.state.doc.sections:
            page.select(s)
    assert win.workspace.unsaved() == [] and win.save_all()
    assert before == {p: p.read_bytes() for p in win.workspace.folder.rglob("*.txt")}


def test_every_item_header_has_a_column_and_widget(win):
    headers = ("ID Name NamePlural PortionName PortionNamePlural Pocket Price SellPrice BPPrice "
               "FieldUse BattleUse Flags Consumable ShowQuantity Move Description").split()
    assert win.page.model.titles() == headers
    assert list(win.page.form.widgets) == headers[1:]


def test_save_and_save_all(win):
    items = win.page
    items.select(sec(items, "POTION"))
    type_into(items.form.widgets["Name"], "X")
    moves = win.show_kind("moves")
    moves.select(sec(moves, "FACADE"))
    type_into(moves.form.widgets["Power"], "80")
    assert win.tabs.tabText(0) == "Items *" and win.tabs.tabText(1) == "Moves *"
    win.save()      # only the current tab
    assert b"Power = 80" in moves.file.path.read_bytes()
    assert b"Name = X\n" not in items.file.path.read_bytes()
    win.save_all()
    assert b"Name = X\n" in items.file.path.read_bytes() and not win.isWindowModified()


def test_external_change_is_not_overwritten(win, monkeypatch):
    win.page.state.rename(sec(win.page, "POTION"), "P2")
    win.page.file.path.write_bytes(b"[OTHER]\n")
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: SB.No)
    assert not win.save() and win.page.file.path.read_bytes() == b"[OTHER]\n"


def test_reload_keeps_the_tab(win):
    win.show_kind("encounters")
    win.reload()
    assert win.page.spec.kind == "encounters"


def test_help(win):
    def hover(button):
        QCursor.setPos(button.mapToGlobal(button.rect().center()))
        at = QPointF(8, 8)
        QApplication.sendEvent(button, QEnterEvent(at, at, QPointF(button.mapToGlobal(QPoint(8, 8)))))
    moves, items = win.tabs.widget(1).help_button, win.tabs.widget(0).help_button
    hover(moves)
    QTest.qWait(400)
    assert win.help.isVisible() and win.tabs.currentIndex() == 0
    assert "TotalPP" in win.help.view.toPlainText()
    QApplication.sendEvent(moves, QEvent(QEvent.Type.Leave))
    QCursor.setPos(win.help.geometry().center())
    QTest.qWait(400)
    assert win.help.isVisible()         # the mouse went into the help
    QCursor.setPos(win.mapToGlobal(QPoint(5, win.height() - 5)))
    QApplication.sendEvent(win.help, QEvent(QEvent.Type.Leave))
    QTest.qWait(500)
    assert not win.help.isVisible()
    win.toggle_help()
    assert win.help.button is items and "SellPrice" in win.help.view.toPlainText()
    QTest.keyClick(win.page.table, Qt.Key.Key_Escape)
    assert not win.help.isVisible()
    win.toggle_help()
    win.reload()
    assert not win.help.isVisible()


# ---- the form --------------------------------------------------------------------------------
def test_typing_is_one_undo_step(win):
    p, before = win.page, raw(win.page)
    p.select(sec(p, "POTION"))
    w = p.form.widgets["Name"]
    type_into(w, "Mega Potion")
    assert sec(p, "POTION").get("Name") == "Mega Potion" == w.text() and win.isWindowModified()
    QTest.keyClick(w, Qt.Key.Key_Z, CTRL)
    assert raw(p) == before and w.text() == "Potion" and not win.isWindowModified()
    win.redo_action.trigger()
    assert w.text() == "Mega Potion"


def test_description_strips_newline_and_hash(win):
    win.page.select(sec(win.page, "POTION"))
    win.page.form.widgets["Description"].setPlainText("one\ntwo #3")
    assert sec(win.page, "POTION").get("Description") == "one two 3"


def test_checkbox_states(win):
    p = win.page
    p.select(sec(p, "TOWNMAP"))
    box = p.form.widgets["ShowQuantity"]
    assert box.checkState() == Qt.CheckState.PartiallyChecked and "false" in box.text()
    box.setCheckState(Qt.CheckState.Checked)
    assert b"KeyItem\nShowQuantity = true\nDesc" in raw(p)
    p.proxy.setData(cell(p, "TOWNMAP", "ShowQuantity"), Qt.CheckState.Unchecked.value,
                    Qt.ItemDataRole.CheckStateRole)
    assert sec(p, "TOWNMAP").get("ShowQuantity") == "false"
    box.setCheckState(Qt.CheckState.PartiallyChecked)
    assert sec(p, "TOWNMAP").get("ShowQuantity") is None


def test_dropdown_search(win):
    p = win.page
    p.select(sec(p, "TM42"))
    w = p.form.widgets["Move"]
    assert w.currentText() == "FACADE - Facade" and w.count() == 4
    type_into(w.lineEdit(), "tail whip")
    QTest.keyClick(w.lineEdit(), Qt.Key.Key_Return)
    assert sec(p, "TM42").get("Move") == "TAILWHIP"
    type_into(w.lineEdit(), "nonsense")
    w.commit()
    assert sec(p, "TM42").get("Move") == "TAILWHIP" and w.currentText() == "TAILWHIP - Tail Whip"


def test_tuple_and_grid(win):
    p = win.show_kind("pokemon")
    s = sec(p, "VULPIX")
    p.select(s)
    type_into(p.form.widgets["BaseStats"].editors[3], "99")
    assert s.get("BaseStats") == "38,41,40,99,50,65"
    grid = p.form.widgets["Moves"]
    assert grid.table.rowCount() == 2 and s.get("Moves") == "1,TAILWHIP,20,FLAMETHROWER"
    grid.table.setCurrentCell(1, 0)
    grid.add_row()
    grid.table.item(2, 0).setText("30")
    grid.table.item(2, 1).setText("FACADE")
    assert s.get("Moves") == "1,TAILWHIP,20,FLAMETHROWER,30,FACADE"
    grid.move_row(-1)
    grid.table.setCurrentCell(0, 0)
    grid.remove_rows()
    assert s.get("Moves") == "30,FACADE,20,FLAMETHROWER"
    evo = p.form.widgets["Evolution"]
    assert evo.cell_type(0, 2) == ("items", "e")
    evo.table.item(0, 1).setText("Level")
    assert evo.cell_type(0, 2) == (None, "u")
    evo.table.item(0, 2).setText("20")
    assert b"Evolution = NINETALES,Level,20\n" in raw(p)


def test_grid_dropdown_cell(win):
    p = win.show_kind("pokemon")
    p.select(sec(p, "VULPIX"))
    table = p.form.widgets["Moves"].table
    table.setCurrentCell(0, 1)
    table.editItem(table.item(0, 1))
    combo = table.findChild(ChoiceCombo)
    type_into(combo.lineEdit(), "facade")
    QTest.keyClick(combo.lineEdit(), Qt.Key.Key_Return)
    assert sec(p, "VULPIX").get("Moves").startswith("1,FACADE,")


def test_blocks(win):
    p = win.show_kind("trainers")
    s, blocks = p.state.doc.sections[0], p.form.blocks
    before = raw(p)
    blocks.list.setCurrentRow(1)
    assert blocks.fields.widgets["Name"].text() == "Foxy"
    type_into(blocks.fields.widgets["Name"], "Rex")
    assert blocks.list.currentRow() == 1 and b"    Name = Rex\n" in raw(p)
    type_into(blocks.fields.widgets["Pokemon"].editors[1], "50")
    assert b"NINETALES,50   # ace" in raw(p) and blocks.list.currentItem().text() == "NINETALES,50"
    blocks.add()
    assert blocks.list.count() == 3 and blocks.list.currentRow() == 2
    blocks.move(-1)
    assert blocks.list.currentRow() == 1
    blocks.remove()
    assert blocks.list.count() == 2
    while p.state.undo_stack.canUndo():
        p.undo_redo(True)
    assert raw(p) == before and s is p.form.section


# ---- the table ---------------------------------------------------------------------------------
def test_table_cell_editing(win):
    p = win.page
    for col, text in (("Price", "123"), ("Pocket", "BattleItems")):
        idx = cell(p, "POTION", col)
        p.table.setCurrentIndex(idx)
        p.table.edit(idx)
        editor = p.table.indexWidget(idx) or QApplication.focusWidget()
        type_into(editor.lineEdit() if hasattr(editor, "lineEdit") else editor, text)
        p.delegate.setModelData(editor, p.proxy, idx)
        p.table.closePersistentEditor(idx)
        assert sec(p, "POTION").get(col) == text


def test_open_cell_editor_is_saved(win):
    p = win.page
    idx = cell(p, "POTION", "Name")
    p.table.setCurrentIndex(idx)
    p.table.edit(idx)
    type_into(QApplication.focusWidget(), "Typed")
    win.save()
    assert b"Name = Typed\n" in p.file.path.read_bytes()


def test_search(win):
    p = win.page

    def found(text, col=0):
        p.search_in.setCurrentIndex(col)
        p.search.setText(text)
        p.apply_search()
        return [p.proxy.index(r, 0).data() for r in range(p.proxy.rowCount())]
    assert found("berry poison") == ["ORANBERRY"]
    assert found("pok\u00e9 ball") == ["POKEBALL"]
    assert found("po", 1) == ["POTION", "POKEBALL"]
    # an edit that stops matching must not make the row vanish or lose the selection
    p.select(sec(p, "POTION"))
    type_into(p.form.widgets["Name"], "X")
    assert p.form.section.id == "POTION" and p.proxy.rowCount() == 2
    encounters = win.show_kind("encounters")
    encounters.search.setText("lappet")
    encounters.apply_search()
    assert encounters.proxy.rowCount() == 1 and encounters.proxy.index(0, 1).data() == "Lappet Town"


def test_sort_is_view_only(win):
    p, before = win.page, raw(win.page)
    p.table.sortByColumn(p.model.titles().index("Price"), Qt.SortOrder.AscendingOrder)
    assert p.proxy.index(0, 0).data() == "TOWNMAP" and raw(p) == before
    p.table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
    assert p.proxy.index(0, 0).data() == "REPEL"


def test_add_duplicate_delete_undo(win, tmp_path, monkeypatch):
    p, before = win.page, raw(win.page)
    p.select(sec(p, "POTION"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("SUPERPOTION", True))
    p.add(copy=True)
    assert p.form.section.id == "SUPERPOTION"
    assert [s.id for s in p.state.doc.sections][3:5] == ["POTION", "SUPERPOTION"]
    assert p.form.widgets["BattleUse"].value() == "OnPokemon"
    p.delete()
    assert raw(p) == before
    p.undo_redo(True)
    p.undo_redo(True)
    assert raw(p) == before and p.form.section.id == "POTION"
    (tmp_path / "PBS" / "a_pkmn.txt").write_bytes(b"VULPIX;;HARDY;HP;FACADE\n")
    win.reload()
    facility = win.show_kind("facility_pokemon")
    facility.add()
    assert facility.model.rowCount() == 2 and facility.issues == []
    facility.state.undo_stack.setClean()


# ---- links between tabs ----------------------------------------------------------------------------
def test_unsaved_additions_appear_in_other_tabs(win):
    moves = win.show_kind("moves")
    moves.state.add("NEWMOVE")
    items = win.show_kind("items")
    assert items.form.widgets["Move"].findData("NEWMOVE") > 0


def test_rename_updates_other_files(win, monkeypatch):
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or SB.Yes)
    p = win.show_kind("moves")
    p.select(sec(p, "FLAMETHROWER"))
    p.form.id_edit.setText("FIREBLAST")
    assert p.form.commit_pending()
    QTest.qWait(20)
    assert len(asked) == 1 and "pokemon.txt: 2" in asked[0]
    pokemon = win.show_kind("pokemon")
    assert b"FLAMETHROWER" not in raw(pokemon) and b"20,FIREBLAST\n" in raw(pokemon)
    assert pokemon.issues == [] and len(win.workspace.unsaved()) == 2
    pokemon.undo_redo(True)
    assert b"20,FLAMETHROWER\n" in raw(pokemon)
    win._refresh_page()
    assert pokemon.issues
    p.state.undo_stack.setClean()
    pokemon.state.undo_stack.setClean()


def test_rename_updates_files_without_a_tab(win, monkeypatch):
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or SB.Yes)
    win.page.state.rename(sec(win.page, "POTION"), "POTION2")
    QTest.qWait(20)
    assert "metadata.txt can't be undone" in asked[0]
    assert "metadata.txt" in [f.name for f in win.workspace.unsaved()] and win.save_all()
    assert b"StartItemStorage = POTION2\n" in (win.workspace.folder / "metadata.txt").read_bytes()


def test_bad_rename_is_rejected(win):
    p = win.page
    p.select(sec(p, "REPEL"))
    p.form.id_edit.setText("TM42")
    assert not win.save() and p.form.section.id == "REPEL" == p.form.id_edit.text()


def test_problems_of_all_files(win):
    p = win.show_kind("trainers")
    p.state.edit(p.state.doc.sections[0], "x", lambda: p.state.doc.sections[0].set("Items", "NOPE"))
    win.show_kind("items")
    assert win.issue_tree.topLevelItemCount() == 0
    win.all_files.setChecked(True)
    assert win.issue_tree.topLevelItemCount() == 1
    win._go_to_issue(win.issue_tree.topLevelItem(0))
    assert win.page is p


def test_file_picker(win, tmp_path):
    (tmp_path / "PBS" / "items_x.txt").write_bytes(b"[NEW]\nName = New\nPocket = Items\n")
    win.reload()
    win.show_kind("items")
    win.tab.picker._choose("items_x.txt")
    assert win.page.file.name == "items_x.txt" and win.page.model.rowCount() == 1


def test_dialogs(win):
    refs = win.workspace.refs
    d = FlagsDialog("Zed,Fling_30", refs.flags("items"), refs.entries("types"))
    d._set_only("Fling_", "Fling_90")
    d.gift_type.setCurrentText("FIRE")
    d._set_only("NaturalGift_", "NaturalGift_FIRE_80")
    assert d.value() == "Zed,Fling_90,NaturalGift_FIRE_80"
    d = ListDialog("Items", "POTION,POTION", refs.options("items"))
    d.add([d.available.item(0)])
    d.remove([d.chosen.item(0)])
    assert d.value() == "POTION,REPEL"
