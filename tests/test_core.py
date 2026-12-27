import os
import zlib
from pathlib import Path

import pytest

from pbs_editor.access import Part, Whole, add_block, block_labels, block_starts, move_block, remove_block
from pbs_editor.document import PbsDocument, PbsError
from pbs_editor.references import base_kind, replace_refs
from pbs_editor.help import help_html
from pbs_editor.help_data import FLAG_HELP, INTRO, MEANINGS, NOTES
from pbs_editor.schema import GRID, ITEMS, LIST, SPECS, TUPLE, default_text, spans, split_values
from pbs_editor.validation import validate_file
from pbs_editor.workspace import OpenFile, Workspace, find_pbs_folder

SAMPLE = Path(__file__).parent.parent / "sample_pbs"
RAW = (SAMPLE / "items.txt").read_bytes()
# Set PBS_DIR to a real project's PBS folder to run the engine tests on it as well.
FOLDERS = [SAMPLE, *([Path(os.environ["PBS_DIR"])] if "PBS_DIR" in os.environ else [])]


def section(doc, id_):
    return next(s for s in doc.sections if s.id == id_)


def put(folder, name, text):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())


def issues(ws, name):
    f = next(f for f in ws.files if f.path.name == name)
    return {(i.section.id if i.section else "", i.key) for i in validate_file(f, ws.refs)}


# ---- the parser -----------------------------------------------------------------
@pytest.mark.parametrize("data", [
    b"", b"\n\n", b"# only a comment", RAW, RAW.replace(b"\n", b"\r\n"), b"\xef\xbb\xbf" + RAW,
    RAW.rstrip(b"\n"),
    b"junk\n[A]\nName=x\n  Price  =  5   # note\r\n\t\n???  # x\n <a> \nName = y\n[B] # c\n# end\n\n",
    "[A]\nName = a\u2028b\x0c\x85c\n\u3000x\n".encode(),
])
@pytest.mark.parametrize("records", [False, True])
def test_round_trip_is_byte_exact(data, records):
    assert PbsDocument.from_bytes(data, records).to_bytes() == data


def edit(doc, id_, key, value):
    Whole(section(doc, id_), ITEMS).set(ITEMS.by_name[key], value, doc.newline)


def test_edit_touches_only_its_line():
    doc = PbsDocument.from_bytes(RAW)
    edit(doc, "FIRESTONE", "Price", "5000")
    assert doc.to_bytes() == RAW.replace(b"Price = 3000   # custom", b"Price = 5000   # custom")


def test_new_property_goes_in_schema_order_and_copies_style():
    doc = PbsDocument.from_bytes(b"[A]\r\nName=a\r\nPrice=5")
    edit(doc, "A", "Pocket", "Items")
    edit(doc, "A", "Description", "d")
    assert doc.to_bytes() == b"[A]\r\nName=a\r\nPocket=Items\r\nPrice=5\r\nDescription=d"
    edit(doc, "A", "Description", None)
    assert doc.to_bytes() == b"[A]\r\nName=a\r\nPocket=Items\r\nPrice=5"


def test_removing_property_keeps_its_comment():
    doc = PbsDocument.from_bytes(b"[A]\nPrice = 5 # why\nName = a\n")
    edit(doc, "A", "Price", None)
    assert doc.to_bytes() == b"[A]\n# why\nName = a\n"


def test_delete_and_restore():
    doc = PbsDocument.from_bytes(RAW)
    before = doc.state()
    doc.remove(section(doc, "FIRESTONE"))
    out = doc.to_bytes().decode()
    assert "Fire Stone" not in out and "# Evolution stones" in out
    doc.remove(doc.sections[0])
    assert doc.to_bytes().startswith(b"# See the documentation")
    doc.restore(before)
    assert doc.to_bytes() == RAW


def test_insert_at_end_without_final_newline():
    doc = PbsDocument.from_bytes(b"[A]\nName = a")
    doc.insert(1, "B")
    assert doc.to_bytes() == b"[A]\nName = a\n#-------------------------------\n[B]\n"


def test_list_file_lines():
    data = b"# Pokemon\nP;I;HARDY;HP,ATK;M,N\n# second\nQ;;BOLD;HP;M"
    doc = PbsDocument.from_bytes(data, records=True)
    spec = SPECS["facility_pokemon"]
    row = Whole(doc.sections[1], spec)
    assert [row.get(f) for f in spec.fields] == ["Q", None, "BOLD", "HP", "M"]
    row.set(spec.fields[1], "I", "\n")
    assert doc.to_bytes() == data.replace(b"Q;;", b"Q;I;")
    doc.remove(doc.sections[1])         # takes its own description along
    assert doc.to_bytes() == data[:data.index(b"# second")]


def test_bad_input(tmp_path):
    with pytest.raises(PbsError):
        edit(PbsDocument.from_bytes(RAW), "POTION", "Name", "No #1")
    with pytest.raises(PbsError, match="Line 2"):
        PbsDocument.from_bytes(b"[A]\nName = Pok\xe9 Ball\n")
    (tmp_path / "items.txt").write_bytes(b"[A]\nName = Pok\xe9\n")
    f = OpenFile(tmp_path / "items.txt", "items.txt", "items")
    assert "UTF-8" in f.error


def test_save_makes_backup(tmp_path):
    p = tmp_path / "items.txt"
    p.write_bytes(RAW)
    doc = PbsDocument.load(p)
    edit(doc, "REPEL", "Price", "1")
    doc.save(p)
    assert p.read_bytes() == doc.to_bytes() != RAW
    assert (tmp_path / "items.txt.bak").read_bytes() == RAW
    assert len(list(tmp_path.iterdir())) == 2


# ---- fields, repeated lines and blocks ----------------------------------------------
def test_split_values():
    assert split_values('a, b ,"c, d",,') == ["a", "b", '"c, d"']
    value = ' x ,  yy'
    assert [value[a:b] for a, b, _ in spans(value)] == ["x", "yy"]


def test_field_kinds():
    kinds = {f.name: f.kind for f in SPECS["pokemon"].fields}
    assert kinds["Moves"] == kinds["Evolution"] == GRID and kinds["TutorMoves"] == LIST
    assert kinds["BaseStats"] == TUPLE


def test_repeated_property_keeps_other_lines():
    data = b"[X]\nName = x\nEvolution = A,Level,5 # early\nEvolution = B,Level,9\nFoo = 1\n"
    doc = PbsDocument.from_bytes(data)
    spec = SPECS["pokemon"]
    access, field = Whole(doc.sections[0], spec), spec.by_name["Evolution"]
    assert access.get(field) == "A,Level,5\nB,Level,9"
    access.set(field, "A,Level,5\nC,Level,7\nB,Level,9", "\n")
    assert doc.to_bytes() == data.replace(b"early\n", b"early\nEvolution = C,Level,7\n")
    access.set(field, None, "\n")
    assert doc.to_bytes() == b"[X]\nName = x\n# early\nFoo = 1\n"


@pytest.mark.parametrize("folder", FOLDERS)
def test_new_lines_match_the_file(folder):
    """Everything that can be added uses the file's own line breaks."""
    for f in Workspace(folder).files:
        doc, spec = f.state.doc, f.spec
        if not doc.sections or spec.records or b"\r\n" not in f.path.read_bytes():
            continue
        s = doc.sections[-1]
        for field in spec.fields:
            Whole(s, spec).set(field, "1,A,1\n2,B,2" if field.multi else "1", doc.newline)
        if spec.block:
            add_block(s, spec, "A", doc.newline)
            for field in spec.block.fields:
                Part(s, spec, len(block_starts(s, spec)) - 1).set(field, "1,A,1", doc.newline)
        data = doc.to_bytes()
        assert data.count(b"\n") == data.count(b"\r\n"), f.name


def test_trainer_blocks():
    data = (SAMPLE / "trainers.txt").read_bytes()
    doc, spec = PbsDocument.from_bytes(data), SPECS["trainers"]
    s, fields = doc.sections[0], {f.name: f for f in spec.block.fields}
    assert block_labels(s, spec) == ["VULPIX,12", "NINETALES,14"]
    assert Part(s, spec, 0).get(fields["Name"]) is None     # belongs to the second one
    Part(s, spec, 0).set(fields["Shiny"], "true", "\n")
    Part(s, spec, 1).set(spec.block.header, "NINETALES,20", "\n")
    Whole(s, spec).set(spec.by_name["Items"], None, "\n")
    assert doc.to_bytes() == (data.replace(b"20\nPokemon", b"20\n    Shiny = true\nPokemon")
                              .replace(b"S,14   #", b"S,20   #").replace(b"Items = POTION,POTION\n", b""))
    Whole(s, spec).set(spec.by_name["Items"], "REPEL", "\n")    # goes before the Pokemon
    assert b"[LEADER_Brock,Brock]\nItems = REPEL\nLoseText" in doc.to_bytes()
    before = doc.to_bytes()
    move_block(s, spec, 0, 1, "\n")
    assert block_labels(s, spec) == ["NINETALES,20", "VULPIX,12"]
    move_block(s, spec, 0, 1, "\n")
    assert doc.to_bytes() == before
    n = add_block(s, spec, "VULPIX,3", "\n")
    Part(s, spec, n).set(fields["Item"], "POTION", "\n")
    assert doc.to_bytes() == before + b"Pokemon = VULPIX,3\n    Item = POTION\n"
    remove_block(s, spec, n, "\n")
    assert doc.to_bytes() == before


def test_encounter_blocks():
    spec = SPECS["encounters"]
    data = (SAMPLE / "encounters.txt").read_bytes()
    doc = PbsDocument.from_bytes(data)
    slots = Part(doc.sections[0], spec, 0)
    assert slots.get(spec.block.fields[0]) == "60,VULPIX,5,7\n40,VULPIX_1,6"
    slots.set(spec.block.fields[0], "60,VULPIX,5,7\n40,VULPIX_1,6\n1,NINETALES,9", "\n")
    assert doc.to_bytes() == data.replace(b"_1,6\n", b"_1,6\n    1,NINETALES,9\n")


@pytest.mark.parametrize("folder", FOLDERS)
def test_whole_folder(folder):
    """Reading and re-setting every value of every file changes nothing."""
    ws, count = Workspace(folder), 0
    for f in ws.files:
        assert not f.error and f.state.doc.to_bytes() == f.path.read_bytes(), f.name
        for s in f.state.doc.sections:
            before = s.state()
            targets = [(Whole(s, f.spec), f.spec.fields)] + [
                (Part(s, f.spec, n), (f.spec.block.header, *f.spec.block.fields))
                for n in range(len(block_starts(s, f.spec)))]
            for access, fields in targets:
                for field in fields:
                    if (value := access.get(field)) is not None:
                        access.set(field, value, f.state.doc.newline)
                        count += 1
            assert s.state() == before, (f.name, s.id)
    assert count > 50


# ---- links between files ---------------------------------------------------------------
def test_kinds():
    assert base_kind("pokemon_forms_Gen_9.txt") == "pokemon_forms"
    assert base_kind("items_Gen_9.txt") == "items"
    assert base_kind("battle_tower_pokemon.txt") == base_kind("cup_x_pkmn_single.txt") == "facility_pokemon"
    assert base_kind("cup_fancy_trainers_single.txt") == "facility_trainers"
    assert base_kind("trainers_x.txt") == "trainers" and base_kind("notes.txt") == "other"
    assert find_pbs_folder(SAMPLE.parent / "sample_pbs") == SAMPLE


def test_references():
    refs = Workspace(SAMPLE).refs
    assert refs.options("moves")["FACADE"] == "Facade"
    assert refs.options("pokemon")["VULPIX_1"] == "Alolan"
    assert refs.options("map")["5"] == "Route 1"
    assert refs.options("@BagPocket")["KeyItems"] == "Key Items"
    assert refs.describe_uses("items", "FIRESTONE") == ["pokemon.txt [VULPIX] Evolution"]
    assert {f.name for f, _, _ in refs.uses("pokemon", "VULPIX")} == {
        "pokemon_forms.txt", "trainers.txt", "encounters.txt", "regional_dexes.txt", "pokemon_metrics.txt"}


def test_replace_refs():
    ws = Workspace(SAMPLE)
    before = {f.name: f.state.doc.to_bytes().decode() for f in ws.files}
    for f in ws.files:
        for s in f.state.doc.sections:
            replace_refs(s, f.spec, ws.game, "pokemon", "VULPIX", "FOXY")
    after = {f.name: f.state.doc.to_bytes().decode() for f in ws.files}
    assert after["encounters.txt"] == before["encounters.txt"].replace("VULPIX", "FOXY")
    assert after["regional_dexes.txt"] == before["regional_dexes.txt"].replace("VULPIX", "FOXY")
    assert "[FOXY,1]" in after["pokemon_forms.txt"] and "Pokemon = FOXY,12" in after["trainers.txt"]
    assert after["items.txt"] == before["items.txt"]
    assert "[FOXY]" in after["pokemon_metrics.txt"] and "[FOXY,1]" in after["pokemon_metrics.txt"]


def test_files_without_a_tab(tmp_path):
    """Some files aren't opened at all; others are only read and updated in the background."""
    for name in ("town_map.txt", "town_map_x.txt", "map_connections.txt", "dungeon_parameters.txt",
                 "Animations/Move/Tackle.txt"):
        put(tmp_path, name, "[0]\n")
    put(tmp_path, "metadata.txt", "[1]\nFoo = a, b\nStartItemStorage = NOPE,POTION\n")
    put(tmp_path, "items.txt", "[POTION]\nPocket = Medicine\nName = Potion\n")
    ws = Workspace(tmp_path)
    assert [f.name for f in ws.files] == ["items.txt", "metadata.txt"] and list(ws.kinds()) == ["items"]
    assert ws.refs.describe_uses("items", "POTION") == ["metadata.txt [1] StartItemStorage"]
    assert issues(ws, "metadata.txt") == set()


# ---- help --------------------------------------------------------------------------------
@pytest.mark.parametrize("folder", FOLDERS)
def test_help_covers_every_tab_and_property(folder):
    refs = Workspace(folder).refs
    for kind, spec in SPECS.items():
        if not spec.tab:
            continue
        html = help_html(kind, refs)
        assert INTRO[kind] and kind in NOTES
        for f in (*spec.fields, *((spec.block.header, *spec.block.fields) if spec.block else ())):
            assert f.tip and f"<b>{f.name}</b>" in html, (kind, f.name)
        assert all(f"<b>{flag}</b>" in html for flag in FLAG_HELP.get(kind, {}))
    for name, meanings in MEANINGS.items():
        assert not meanings.keys() - refs.options("@" + name).keys(), name
    assert not refs.options("@Evolution").keys() - MEANINGS["Evolution"].keys()


def test_help_shows_what_plugins_and_files_add(tmp_path):
    put(tmp_path, "items.txt", "[A]\nFlags = fling_30,NaturalGift_FIRE_60,Mine\n")
    refs = Workspace(tmp_path).refs
    refs.game.registry["BagPocket"] = {"Mine": "My pocket"}
    html = help_html("items", refs)
    assert "Also in your files: Mine." in html and "Mine (My pocket)" in html
    assert "Mulch" in refs.flags("items") and "Fling_N" not in refs.flags("items")


@pytest.mark.parametrize("packed", [True, False])
def test_lists_from_game_scripts(tmp_path, packed):
    code = b'''MECHANICS_GENERATION = 9
  ITEM_SELL_PRICE_DIVISOR              = (MECHANICS_GENERATION >= 9) ? 4 : 2
GameData::BagPocket.register({
  :id   => :KeyItems,
  :name => _INTL("Key Items"),
})
GameData::BagPocket.register({
  :id            => :Mail,
  :parent_pocket => :Items
})
GameData::Evolution.register({
  :id        => :Plugin,
  :parameter => :Item
})
class Battle::Move::MyEffect < Battle::Move
'''
    put(tmp_path, "PBS/items.txt", "[A]\nName = a\nPocket = 1\nPrice = 100\n")
    put(tmp_path, "PBS/pokemon.txt", "[P]\nName = p\nEvolution = P,Plugin,NOPE\nEvolution = P,Plugin\n")
    (tmp_path / "Data" / "Scripts").mkdir(parents=True)
    if packed:
        junk = b"\x04\x08[\x06x\x9cnot zlib"
        (tmp_path / "Data" / "Scripts.rxdata").write_bytes(
            junk + zlib.compress(b"puts 1") + b"i\x06" + zlib.compress(code) + b"end")
    else:
        (tmp_path / "Data" / "Scripts" / "a.rb").write_bytes(code)
    ws = Workspace(find_pbs_folder(tmp_path))
    assert ws.game.from_scripts and ws.game.sell_divisor == 4
    assert ws.refs.options("@BagPocket") == {"KeyItems": "Key Items", "Mail": "in Items"}
    assert ws.refs.options("functions") == {"MyEffect": ""}
    s = ws.files[0].state.doc.sections[0]
    assert default_text("items", s, ITEMS.by_name["SellPrice"], ws.game.sell_divisor) == "25"
    assert issues(ws, "items.txt") == {("A", "Pocket")}
    assert [i.message for i in validate_file(ws.files[1], ws.refs)] == [
        "'NOPE' is not defined in items.txt.", "Evolution is missing: Parameter."]


# ---- checks ---------------------------------------------------------------------------------
def test_sample_is_clean():
    ws = Workspace(SAMPLE)
    assert [i.message for f in ws.files for i in validate_file(f, ws.refs)] == []


def test_item_checks(tmp_path):
    for name in ("moves.txt", "types.txt"):
        (tmp_path / name).write_bytes((SAMPLE / name).read_bytes())
    put(tmp_path, "items.txt", "[1A]\n # x\nName = a\nPocket = Items\nPrice = -1\nFieldUse = TM\n"
                               "Consumable = maybe\n[B]\nMove = NOPE\nFoo = 1\nFlags = NaturalGift_X_80\n"
                               "[B]\nName = b, c\n")
    assert issues(Workspace(tmp_path), "items.txt") == {
        ("1A", ""), ("1A", "ID"), ("1A", "Price"), ("1A", "Move"), ("1A", "Consumable"), ("B", "ID"),
        ("B", "Pocket"), ("B", "Move"), ("B", "Foo"), ("B", "Name"), ("B", "FieldUse"), ("B", "Flags")}


def test_other_checks(tmp_path):
    for name in ("items.txt", "types.txt", "pokemon.txt", "trainer_types.txt", "moves.txt"):
        (tmp_path / name).write_bytes((SAMPLE / name).read_bytes())
    put(tmp_path, "moves_x.txt", "[A]\nCategory = Status\nPower = 5\n[FACADE]\nCategory = Status\n")
    put(tmp_path, "trainers.txt", "[LEADER_Brock,A]\n[LEADER_Brock,B]\nItem = POTION\nPokemon = VULPIX,101\n"
                                  "  # fine here\n EV = 252,252,252\n Ball = POTION\n IV = 32\n"
                                  "[LEADER_Brock,B,0]\nPokemon = VULPIX,5\n[NOBODY,C]\nPokemon = VULPIX\n")
    put(tmp_path, "encounters.txt", "[1]\nLand\n 5,VULPIX,9,3\n 5,NOBODY,1\nSky\n")
    put(tmp_path, "regional_dexes.txt", "[0]\nVULPIX,VULPIX\n")
    put(tmp_path, "pokemon_forms.txt", "[VULPIX,0]\n[VULPIX]\n")
    ws = Workspace(tmp_path)
    assert issues(ws, "moves_x.txt") == {("A", "Power"), ("FACADE", "ID")}
    assert issues(ws, "trainers.txt") == {
        ("LEADER_Brock,A", "Pokemon"), ("LEADER_Brock,B", "Item"), ("LEADER_Brock,B", "Pokemon"),
        ("LEADER_Brock,B", "EV"), ("LEADER_Brock,B", "Ball"), ("LEADER_Brock,B", "IV"),
        ("LEADER_Brock,B", "ID"), ("LEADER_Brock,B,0", "ID"), ("NOBODY,C", "ID"), ("NOBODY,C", "Pokemon")}
    assert issues(ws, "encounters.txt") == {("1", "Slots"), ("1", "Type")}
    assert issues(ws, "regional_dexes.txt") == {("0", "Species")}
    assert issues(ws, "pokemon_forms.txt") == {("VULPIX,0", "ID"), ("VULPIX", "ID")}


def test_facility_checks(tmp_path):
    put(tmp_path, "battle_facility_lists.txt",
        "[DefaultTrainerList]\nTrainers = a_trainers.txt\nPokemon = a_pkmn.txt\n")
    put(tmp_path, "a_trainers.txt", '[0]\nEndSpeechWin = "Yes, I won!"\nPokemonNos = 0,1\n[0]\nPokemonNos = 2\n')
    put(tmp_path, "a_pkmn.txt", "P;I;HARDY;HP,ATK;M,,,\nP;;HARDY;HP;M\n")
    ws = Workspace(tmp_path)
    assert [i.message for i in validate_file(ws.files[2] if ws.files[2].path.name == "x" else
            next(f for f in ws.files if f.path.name == "a_trainers.txt"), ws.refs)] == [
        "2 is too high; the Pokémon file ends at 1."]
    assert issues(ws, "a_pkmn.txt") == set()
