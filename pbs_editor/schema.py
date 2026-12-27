"""What every v22 PBS file looks like.

Field codes are Essentials' own schema codes: i/u/v integers (any, 0+, 1+), f decimal,
b true/false, s text, q rest of the line, m ID, e/y value from a list. Upper case = optional,
leading * = repeats within the line, leading ^ = property is repeated on several lines.
"^*e" (ours) is a line that is itself a list.

refs says where the values of each part come from:
  "items", "moves"...  IDs defined in those PBS files      "@Target"  GameData::Target
  "=Gender"            fixed list in CHOICES below         "map"      map numbers
  "file:Audio/BGM"     files in the game folder            "functions" move function codes
  "evo"                depends on the evolution method
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from functools import cached_property

TEXT, LONGTEXT, NUMBER, CHOICE, BOOL, FLAGS, LIST, TUPLE, GRID = (
    "text", "longtext", "number", "choice", "bool", "flags", "list", "tuple", "grid")

# name -> (values offered, extra values that are also accepted)
CHOICES = {
    "Category": (("Physical", "Special", "Status"), ()),
    "FieldUse": (("OnPokemon", "Direct", "TM", "HM", "TR"), ()),
    "BattleUse": (("OnPokemon", "OnMove", "OnBattler", "OnFoe", "Direct"), ()),
    "TrainerGender": (("Male", "Female", "Unknown"),
                      ("male", "M", "m", "0", "female", "F", "f", "1", "unknown", "Other", "other",
                       "Mixed", "mixed", "X", "x", "2")),
    "PokemonGender": (("male", "female"), ("Male", "m", "M", "0", "Female", "f", "F", "1")),
    "FacilityStat": (("HP", "ATK", "DEF", "SA", "SD", "SPD"), ("SPATK", "SPDEF")),
}


@dataclass(frozen=True)
class Field:
    name: str
    code: str
    refs: tuple[str | None, ...] = ()
    tip: str = ""
    default: str = ""
    labels: tuple[str, ...] = ()        # names of the parts, for multi-part values
    force_kind: str = ""
    rows: bool = False                  # value is on lines without "Key ="

    @cached_property
    def multi(self) -> bool:
        return self.code.startswith("^")

    @cached_property
    def repeat(self) -> bool:
        return "*" in self.code

    @cached_property
    def parts(self) -> str:
        return self.code.lstrip("^*")

    @cached_property
    def kind(self) -> str:
        if self.force_kind:
            return self.force_kind
        if self.multi or (self.repeat and len(self.parts) > 1):
            return GRID
        if self.repeat:
            return FLAGS if self.name == "Flags" else LIST if self.ref(0) else TEXT
        if len(self.parts) > 1:
            return TUPLE
        if self.ref(0):
            return CHOICE
        return {"b": BOOL, "q": LONGTEXT}.get(self.parts, NUMBER if self.parts in "iuvf" else TEXT)

    def ref(self, part: int) -> str | None:
        return self.refs[part] if part < len(self.refs) else None

    def label(self, part: int) -> str:
        if part < len(self.labels):
            return self.labels[part]
        return self.name if len(self.parts) == 1 else f"Value {part + 1}"


@dataclass(frozen=True)
class Block:
    """A group inside a section: a trainer's Pokemon, an encounter type..."""
    title: str
    header: Field
    fields: tuple[Field, ...]
    style: str = "key"          # "key": "Pokemon = X,5"; "bare": "Land,21"

    def is_start(self, line) -> bool:
        if self.style == "key":
            return line.kind == "prop" and line.key == self.header.name
        return line.kind == "row" and not line.value[:1].isdigit()


@dataclass(frozen=True)
class Spec:
    kind: str
    title: str
    fields: tuple[Field, ...] = ()
    id_field: Field = Field("ID", "m")
    id_hint: str = "Letters, digits and _ only, e.g. SUPERPOTION"
    unique: bool = True
    block: Block | None = None
    separator: str = ""         # set for list files: what separates the fields of a line
    strict_comments: bool = True    # compiler rejects " # indented comment"
    tab: bool = True            # False: only read, and updated when an ID is renamed
    by_name: dict = dc_field(default_factory=dict, compare=False)
    order: tuple = ()

    def __post_init__(self):
        by_name = {f.name: f for f in self.fields if not f.rows}
        order = tuple(by_name)
        if self.block:
            for f in self.block.fields:
                if not f.rows:
                    by_name[f.name] = f
            if self.block.style == "key":
                by_name[self.block.header.name] = self.block.header
                order += (self.block.header.name,)
        object.__setattr__(self, "by_name", by_name)
        object.__setattr__(self, "order", order)

    @property
    def records(self) -> bool:
        return bool(self.separator)

    def field_for(self, line) -> Field | None:
        """The definition that applies to one body line."""
        if line.kind == "prop":
            return self.by_name.get(line.key)
        if line.kind != "row":
            return None
        rows = next((f for f in (*self.fields, *(self.block.fields if self.block else ()))
                     if f.rows), None)
        if self.block and self.block.style != "key" and self.block.is_start(line):
            return self.block.header
        return rows


F = Field
BGM = ("file:Audio/BGM",)
STATS = ("HP", "Attack", "Defense", "Speed", "Sp. Atk", "Sp. Def")
FLAGS_FIELD = F("Flags", "*s", tip="Labels that give it special behaviour.")
TRAINER_ID = F("ID", "esU", ("trainer_types", None, None), labels=("Trainer type", "Name", "Version"))
SPECIES_ID = F("ID", "eV", ("pokemon", None), labels=("Species", "Form"))
FORM_HINT = "Species and form number, e.g. PIKACHU,1"

ITEMS = Spec("items", "Items", (
    F("Name", "s", tip="Name shown in the game.", default="Unnamed"),
    F("NamePlural", "s", tip="Plural form of the name.", default="Unnamed"),
    F("PortionName", "s", tip='Name for one portion, e.g. "bag of Stardust".'),
    F("PortionNamePlural", "s", tip='Plural portion name, e.g. "bags of Stardust".'),
    F("Pocket", "y", ("@BagPocket",), "Bag pocket the item goes in. Always needed in v22."),
    F("Price", "u", tip="Buying price.", default="0"),
    F("SellPrice", "u", tip="Selling price. By default it is worked out from Price."),
    F("BPPrice", "u", tip="Price in Battle Points.", default="1"),
    F("FieldUse", "e", ("=FieldUse",), "How the item is used outside battle. Empty = it can't be."),
    F("BattleUse", "e", ("=BattleUse",), "How the item is used in battle. Empty = it can't be."),
    FLAGS_FIELD,
    F("Consumable", "b", tip="Whether using the item uses it up. By default true, except for Key Items, "
                             "TMs and HMs."),
    F("ShowQuantity", "b", tip="Whether the Bag shows how many there are. Only useful for Key Items, TMs "
                               "and HMs, which hide it by default."),
    F("Move", "e", ("moves",), "Move taught by a TM, HM or TR."),
    F("Description", "q", tip="Text shown in the Bag. In v22, machines without one use the move's."),
))

MOVES = Spec("moves", "Moves", (
    F("Name", "s", tip="Name shown in the game.", default="Unnamed"),
    F("Type", "e", ("types",), "Type of the move."),
    F("Category", "e", ("=Category",), "Physical uses Attack, Special uses Sp. Atk, Status does no damage.",
      default="Status"),
    F("Power", "u", tip="Base damage. 1 means it is worked out in the move's code.", default="0"),
    F("Accuracy", "u", tip="Chance to hit in %. 0 means the move never misses.", default="100"),
    F("TotalPP", "u", tip="PP without PP Ups. 0 means it never runs out.", default="5"),
    F("Target", "e", ("@Target",), "Who the move can hit.", default="None"),
    F("Priority", "i", tip="Higher goes first, e.g. Quick Attack is 1. Can be negative.", default="0"),
    F("FunctionCode", "s", ("functions",), "Which effect the move has. Each one is a class in the scripts "
                                           "(Battle::Move::...).", default="None"),
    FLAGS_FIELD,
    F("EffectChance", "u", tip="Chance in % of the additional effect, e.g. 10 for a 10% burn chance.",
      default="0"),
    F("Description", "q", tip="Text shown in the game.", default="???"),
))

_SPECIES = {f.name: f for f in (
    F("Name", "s", tip="Name shown in the game.", default="Unnamed"),
    F("FormName", "q", tip="Name of this form, e.g. Alolan.", force_kind=TEXT),
    F("PokedexForm", "u", tip="Form shown in the Pokédex instead of this one."),
    F("MegaStone", "e", ("items",), "Makes this a Mega form: item needed to Mega Evolve into it."),
    F("MegaMove", "e", ("moves",), "Makes this a Mega form: move needed to Mega Evolve into it, as Rayquaza "
                                   "does."),
    F("UnmegaForm", "u", tip="Form it goes back to after Mega Evolving.", default="0"),
    F("MegaMessage", "u", tip="Message shown when Mega Evolving: 0 = normal, 1 = Rayquaza's.", default="0"),
    F("Types", "*e", ("types",), "One or two types.", default="NORMAL"),
    F("BaseStats", "vvvvvv", labels=STATS, tip="Base stats. Note the order: Speed comes before Sp. Atk."),
    F("GenderRatio", "e", ("@GenderRatio",), "How many are female.", default="Female50Percent"),
    F("GrowthRate", "e", ("@GrowthRate",), "How much Exp it needs to level up.", default="Medium"),
    F("BaseExp", "v", tip="Base Exp for defeating it.", default="100"),
    F("EVs", "*ev", ("@Stat", None), "EVs gained by defeating it.", labels=("Stat", "Amount")),
    F("CatchRate", "u", tip="0 to 255. Higher is easier to catch.", default="255"),
    F("Happiness", "u", tip="Happiness when caught, 0 to 255.", default="70"),
    F("Abilities", "*e", ("abilities",), "One or two normal abilities."),
    F("HiddenAbilities", "*e", ("abilities",), "Abilities it only has in special cases."),
    F("Moves", "*ie", (None, "moves"), "Level-up moves. Level 0 = learned on evolving.",
      labels=("Level", "Move")),
    F("TutorMoves", "*e", ("moves",), "Moves it can learn from TMs, HMs, TRs and Move Tutors."),
    F("EggMoves", "*e", ("moves",), "Moves it can inherit by breeding."),
    F("EggGroups", "*e", ("@EggGroup",), "Species that share a group can breed. Undiscovered can't breed.",
      default="Undiscovered"),
    F("HatchSteps", "v", tip="Steps until its egg hatches.", default="1"),
    F("Incense", "e", ("items",), "Item a parent must hold to get an egg of this species."),
    F("Offspring", "*e", ("pokemon",), "Species that can be in this species' eggs, if not just itself."),
    F("Height", "f", tip="In metres."),
    F("Weight", "f", tip="In kilograms. Some moves use it."),
    F("Color", "e", ("@BodyColor",), "Body colour, used by the Pokédex search."),
    F("Shape", "e", ("@BodyShape",), "Body shape, used by the Pokédex search."),
    F("Habitat", "e", ("@Habitat",), "Where it lives. For information only."),
    F("Category", "s", tip='Pokédex category without the word "Pokémon", e.g. Seed.', default="???"),
    F("Pokedex", "q", tip="Pokédex entry.", default="???"),
    F("Generation", "i", tip="Generation it first appeared in. For information only."),
    FLAGS_FIELD,
    F("WildItemCommon", "*e", ("items",), "Item wild ones may hold (common)."),
    F("WildItemUncommon", "*e", ("items",), "Item wild ones may hold (uncommon)."),
    F("WildItemRare", "*e", ("items",), "Item wild ones may hold (rare)."),
    F("Evolutions", "*ees", ("pokemon", "@Evolution", "evo"), "Older format with all evolutions on one line. "
                                                             "Use Evolution instead.",
      labels=("Species", "Method", "Parameter")),
    F("Evolution", "^eeS", ("pokemon", "@Evolution", "evo"), "What it evolves into and how. One line each.",
      labels=("Species", "Method", "Parameter")),
)}
_FORM_ONLY = ("PokedexForm", "MegaStone", "MegaMove", "UnmegaForm", "MegaMessage")
_BASE_ONLY = ("Name", "GenderRatio", "GrowthRate", "Incense")


def _form_field(f: Field) -> Field:
    default = f.default if f.name in _FORM_ONLY or f.name == "FormName" else "same as the base form"
    return Field(f.name, f.code, f.refs, f.tip, default, f.labels, f.force_kind)


POKEMON = Spec("pokemon", "Pokémon", tuple(f for n, f in _SPECIES.items() if n not in _FORM_ONLY),
               id_hint="Letters, digits and _ only, e.g. PIKACHU")
POKEMON_FORMS = Spec("pokemon_forms", "Pokémon forms",
                     tuple(_form_field(f) for n, f in _SPECIES.items() if n not in _BASE_ONLY),
                     F("ID", "ev", ("pokemon", None), labels=("Species", "Form")), FORM_HINT)
SHADOW_POKEMON = Spec("shadow_pokemon", "Shadow Pokémon", (
    F("GaugeSize", "v", tip="Size of the Heart Gauge. Bigger takes longer to purify.", default="4000"),
    F("Moves", "*e", ("moves",), "Its Shadow moves, up to four.", default="SHADOWRUSH"), FLAGS_FIELD,
), SPECIES_ID, "Species, or species and form, e.g. PIKACHU,1")

ABILITIES = Spec("abilities", "Abilities", (
    F("Name", "s", tip="Name shown in the game.", default="Unnamed"),
    F("Description", "q", tip="Text shown on the summary screen.", default="???"), FLAGS_FIELD,
), id_hint="Letters, digits and _ only, e.g. LEVITATE")
TYPES = Spec("types", "Types", (
    F("Name", "s", tip="Name shown in the game.", default="Unnamed"),
    F("IconPosition", "u", tip="Row in the type icons picture, starting at 0.", default="0"),
    F("IsSpecialType", "b", tip="Moves of this type are special. Only used if your game's moves don't have "
                                "their own category (as in Gen 3).", default="false"),
    F("IsPseudoType", "b", tip="Not a real type, like ???. Ignored by effects that pick a type.",
      default="false"),
    F("Weaknesses", "*m", ("types",), "Types that are super effective against it."),
    F("Resistances", "*m", ("types",), "Types that are not very effective against it."),
    F("Immunities", "*m", ("types",), "Types that don't affect it."),
    FLAGS_FIELD,
), id_hint="Letters, digits and _ only, e.g. FIRE")

TRAINERS = Spec("trainers", "Trainers", (
    F("Items", "*e", ("items",), "Items the trainer can use in battle. List one twice to give two."),
    F("LoseText", "q", tip="What the trainer says after losing.", default="..."),
), TRAINER_ID, "Trainer type, name and optional version, e.g. CAMPER,Liam,1", block=Block(
    "Pokémon", F("Pokemon", "ev", ("pokemon", None), "Species and level. The lines below it belong to this "
                                                     "Pokémon.", labels=("Species", "Level")), (
        F("Form", "u", tip="Form number.", default="0"),
        F("Name", "s", tip="Nickname."),
        F("Moves", "*e", ("moves",), "Up to four moves.", default="its latest level-up moves"),
        F("Ability", "e", ("abilities",), "A particular ability, even one it can't normally have."),
        F("AbilityIndex", "u", tip="Which of its own abilities: 0 or 1 = normal, 2 and up = hidden.",
          default="0"),
        F("Item", "e", ("items",), "Item it holds."),
        F("Gender", "e", ("=PokemonGender",), "Gender.", default="same as the trainer"),
        F("Nature", "e", ("@Nature",), "Nature.", default="always the same for this species and trainer type"),
        F("IV", "uUUUUU", labels=STATS, tip="IVs, 0 to 31. One number is used for every stat.",
          default="half its level"),
        F("EV", "uUUUUU", labels=STATS, tip="EVs, up to 252 each and 510 in total. One number is used for "
                                            "every stat.", default="1.5 × its level, up to 85"),
        F("Happiness", "u", tip="0 to 255.", default="same as the species"),
        F("Shiny", "b", tip="Whether it is shiny.", default="false"),
        F("SuperShiny", "b", tip="Whether it is a square shiny.", default="false"),
        F("Shadow", "b", tip="Whether it is a Shadow Pokémon. These are never shiny.", default="false"),
        F("Ball", "e", ("items",), "Poké Ball it is in.", default="from the trainer type"),
    )), strict_comments=False)
TRAINER_TYPES = Spec("trainer_types", "Trainer types", (
    F("Name", "s", tip="Title shown before the trainer's name, e.g. Gym Leader.", default="Unnamed"),
    F("Gender", "e", ("=TrainerGender",), "Gender of these trainers.", default="Unknown"),
    F("BaseMoney", "u", tip="Prize money = this × the highest level in their party.", default="30"),
    F("SkillLevel", "u", tip="How clever the trainer is in battle.", default="same as BaseMoney"),
    F("PokeBall", "e", ("items",), "Ball that all their Pokémon are in."),
    FLAGS_FIELD,
    F("IntroBGM", "s", BGM, "Music when they spot you."),
    F("BattleBGM", "s", BGM, "Music during the battle."),
    F("VictoryBGM", "s", BGM, "Music after beating them."),
), id_hint="Letters, digits and _ only, e.g. CAMPER")

ENCOUNTERS = Spec("encounters", "Encounters", (), F("ID", "vU", ("map", None), labels=("Map", "Version")),
                  "Map number and optional version, e.g. 005 or 005,1", block=Block(
    "Encounter types", F("Type", "eU", ("@EncounterType", None), "How they are met, and the chance of an "
                         "encounter per step (higher = more often).", labels=("Type", "Step chance")), (
        F("Slots", "^vevV", (None, "pokemon", None, None), "Who can appear and at what level. "
          "A higher chance number means more common.", rows=True,
          labels=("Chance", "Species", "Min. level", "Max. level")),
    ), style="bare"), strict_comments=False)
BERRY_PLANTS = Spec("berry_plants", "Berry plants", (
    F("HoursPerStage", "v", tip="Real hours per growth stage.", default="3"),
    F("DryingPerHour", "u", tip="How much the soil dries per hour, out of 100.", default="15"),
    F("Yield", "uv", labels=("Minimum", "Maximum"), tip="How many berries it gives.", default="2,5"),
), F("ID", "m", ("items",)), "ID of the berry item, e.g. ORANBERRY")
RIBBONS = Spec("ribbons", "Ribbons", (
    F("Name", "s", tip="Name shown in the game.", default="Unnamed"),
    F("IconPosition", "u", tip="Position in the ribbon icons picture, starting at 0.", default="0"),
    F("Description", "q", tip="Text shown in the game.", default="???"), FLAGS_FIELD,
), id_hint="Letters, digits and _ only, e.g. CHAMPION")
REGIONAL_DEXES = Spec("regional_dexes", "Regional Dexes", (
    F("Species", "^*e", ("pokemon",), "Species in Dex order. Each row is one line of the file, e.g. an "
      "evolution family.", rows=True, labels=("Species (comma-separated)",)),
), F("ID", "u"), "Dex number, e.g. 0", strict_comments=False)
PHONE = Spec("phone", "Phone", tuple(
    F(n, "^q", tip=tip, labels=("Message",)) for n, tip in (
        ("Intro", "First line of the call."),
        ("IntroMorning", "Used instead of Intro in the morning."),
        ("IntroAfternoon", "Used instead of Intro in the afternoon."),
        ("IntroEvening", "Used instead of Intro in the evening."),
        ("Body", "Main part of the call."),
        ("Body1", "Main part of the call in two halves: the first half."),
        ("Body2", "Main part of the call in two halves: the second half."),
        ("BattleRequest", "Said when they are ready for a rematch."),
        ("BattleRemind", "Said in later calls, to remind you of the rematch."),
        ("End", "Last line of the call."))),
    TRAINER_ID, "Default, or a trainer, e.g. CAMPER,Liam,1")
DUNGEON_TILESETS = Spec("dungeon_tilesets", "Dungeon tilesets", (
    F("Autotile", "^um", tip="Autotile number and what it is used for.", labels=("Autotile", "Used for")),
    F("Tile", "^um", tip="Tile number in the tileset and what it is used for.", labels=("Tile", "Used for")),
    F("SnapToLargeGrid", "b", tip="Rooms and corridors line up with 2x2 squares.", default="false"),
    F("LargeVoidTiles", "b", tip="Void tiles are 2x2.", default="false"),
    F("LargeWallTiles", "b", tip="Wall tiles are 2 tiles long.", default="false"),
    F("LargeFloorTiles", "b", tip="Floor tiles are 2x2.", default="false"),
    F("DoubleWalls", "b", tip="Walls are two tiles thick.", default="false"),
    F("FloorPatchUnderWalls", "b", tip="Floor patches may continue under walls.", default="false"),
    F("ThinNorthWallOffset", "i", tip="Added to the tile number of a north wall that has another wall right "
                                      "behind it.", default="0"), FLAGS_FIELD,
), F("ID", "u"), "Tileset number, e.g. 23")
FACILITY_LISTS = Spec("battle_facility_lists", "Battle facilities", (
    F("Trainers", "s", ("file:PBS",), "File with the trainers."),
    F("Pokemon", "s", ("file:PBS",), "File with the Pokémon they use."),
    F("Challenges", "*s", tip="IDs of the challenges that use these files. Not for DefaultTrainerList."),
), F("ID", "s"), "DefaultTrainerList or TrainerList", unique=False)
FACILITY_TRAINERS = Spec("facility_trainers", "Facility trainers", (
    F("Type", "e", ("trainer_types",), "Trainer type."), F("Name", "s", tip="Trainer's name."),
    F("BeginSpeech", "s", tip="Said before the battle.", force_kind=LONGTEXT),
    F("EndSpeechWin", "s", tip="Said when the trainer wins.", force_kind=LONGTEXT),
    F("EndSpeechLose", "s", tip="Said when the trainer loses.", force_kind=LONGTEXT),
    F("PokemonNos", "*u", tip="Pokémon they may use: line numbers in the matching facility Pokémon file, "
                              "starting at 0."),
), F("ID", "s"), "Any label, e.g. 051", unique=False)
FACILITY_POKEMON = Spec("facility_pokemon", "Facility Pokémon", (
    F("Species", "e", ("pokemon",), "Species."), F("Item", "E", ("items",), "Item it holds."),
    F("Nature", "e", ("@Nature",), "Nature."),
    F("EVs", "*e", ("=FacilityStat",), "Stats that share the EVs."),
    F("Moves", "*e", ("moves",), "Up to four moves."),
), F("ID", "q"), unique=False, separator=";")
OTHER = Spec("other", "Other files", id_field=F("ID", "s"), id_hint="Section name", unique=False,
             strict_comments=False)

# Not shown in the editor. They are still read because they use IDs (or map names) from other files.
METRICS = Spec("pokemon_metrics", "Sprite metrics", id_field=SPECIES_ID, tab=False)
MAP_METADATA = Spec("map_metadata", "Map metadata", id_field=F("ID", "u"), tab=False)
METADATA = Spec("metadata", "Metadata", (
    F("StartItemStorage", "*e", ("items",)), F("TrainerType", "e", ("trainer_types",)),
), F("ID", "u"), tab=False)
# Not opened at all.
IGNORED = ("map_connections", "town_map", "dungeon_parameters")

SPECS = {s.kind: s for s in (
    ITEMS, MOVES, POKEMON, POKEMON_FORMS, SHADOW_POKEMON, ABILITIES, TYPES, TRAINERS, TRAINER_TYPES,
    ENCOUNTERS, BERRY_PLANTS, RIBBONS, REGIONAL_DEXES, PHONE, DUNGEON_TILESETS, FACILITY_LISTS,
    FACILITY_TRAINERS, FACILITY_POKEMON, OTHER, METRICS, MAP_METADATA, METADATA)}

NUMBERED_POCKETS = ("Items", "Medicine", "Poké Balls", "TMs & HMs",     # v21 and earlier
                    "Berries", "Mail", "Battle Items", "Key Items")
MACHINE_USES = ("TM", "HM", "TR")
ID_RE = re.compile(r"^(?![0-9])\w+$")
_TRUE = re.compile(r"^(1|true|t|yes|y)$", re.I)
_FALSE = re.compile(r"^(0|false|f|no|n)$", re.I)


def parse_bool(value: str | None) -> bool | None:
    if value and _TRUE.match(value):
        return True
    if value and _FALSE.match(value):
        return False
    return None


def split_flags(value: str | None) -> list[str]:
    return [f.strip() for f in (value or "").split(",") if f.strip()]


def spans(value: str, sep: str = ",") -> list[tuple[int, int, str]]:
    """Split a value like the compiler does: (start, end, text). Quotes protect separators."""
    chunks = value.split(sep)
    if '"' in value:
        merged: list[str] = []
        for c in chunks:
            if merged and merged[-1].count('"') % 2:
                merged[-1] += sep + c
            else:
                merged.append(c)
        chunks = merged
    out, pos = [], 0
    for c in chunks:
        text = c.strip()
        start = pos + len(c) - len(c.lstrip())
        out.append((start, start + len(text), text))
        pos += len(c) + len(sep)
    while out and not out[-1][2]:
        out.pop()           # Ruby's split drops empty values at the end
    return out


def split_values(value: str | None, sep: str = ",") -> list[str]:
    return [text for _, _, text in spans(value or "", sep)]


def default_text(kind: str, section, field: Field, sell_divisor: int | None = None) -> str:
    """The value the game uses when a property is left out ("" = not known)."""
    if kind == "items" and section is not None:
        if field.name == "SellPrice":
            price = section.get("Price") or "0"
            ok = sell_divisor and re.fullmatch(r"[0-9]+", price)
            return str(int(price) // sell_divisor) if ok else ""
        if field.name in ("Consumable", "ShowQuantity"):
            important = ("keyitem" in split_flags((section.get("Flags") or "").lower())
                         or section.get("FieldUse") in ("TM", "HM"))
            return "false" if important else "true"
    return field.default
