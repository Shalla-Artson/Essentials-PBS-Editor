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

from . import animation_data as anim

TEXT, LONGTEXT, NUMBER, CHOICE, BOOL, FLAGS, LIST, TUPLE, GRID, COMMANDS = (
    "text", "longtext", "number", "choice", "bool", "flags", "list", "tuple", "grid", "commands")

# name -> (values offered, extra values that are also accepted)
CHOICES = {
    "Category": (("Physical", "Special", "Status"), ()),
    "FieldUse": (("OnPokemon", "Direct", "TM", "HM", "TR"), ()),
    "BattleUse": (("OnPokemon", "OnMove", "OnBattler", "OnFoe", "Direct"), ()),
    "TrainerGender": (("Male", "Female", "Unknown"),
                      ("male", "M", "m", "0", "female", "F", "f", "1", "unknown", "Other", "other",
                       "Mixed", "mixed", "X", "x", "2")),
    "PokemonGender": (("male", "female"), ("Male", "m", "M", "0", "Female", "f", "F", "1")),
    "Side": (("N", "E", "S", "W"), ("North", "East", "South", "West")),
    "FacilityStat": (("HP", "ATK", "DEF", "SA", "SD", "SPD"), ("SPATK", "SPDEF")),
    "AnimationType": (("Move", "OppMove", "Common", "OppCommon"), ()),
    "Focus": (anim.FOCUS_TYPES, ()),
    "Interpolation": (anim.INTERPOLATION_TYPES, ()),
    "Emitter": (anim.EMITTER_TYPES, ()),
    "InitialAngle": (anim.PARTICLE_INITIAL_ANGLES, ()),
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
    shown: int = 0                      # parts after this one are hidden while empty
    when: str = ""                      # metadata.txt: "global" or "player" only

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
    """A group inside a section: a trainer's Pokemon, a town map Point, a <Particle>..."""
    title: str
    header: Field
    fields: tuple[Field, ...]
    style: str = "key"          # "key": "Pokemon = X,5"; "angle": "<Name>"; "bare": "Land,21"

    def is_start(self, line) -> bool:
        if self.style == "key":
            return line.kind == "prop" and line.key == self.header.name
        if line.kind != "row":
            return False
        return line.value.startswith("<") if self.style == "angle" else not line.value[:1].isdigit()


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
    by_name: dict = dc_field(default_factory=dict, compare=False)
    order: tuple = ()

    def __post_init__(self):
        by_name = {f.name: f for f in self.fields if not f.rows}
        order = tuple(by_name)
        if self.block:
            for f in self.block.fields:
                if f.kind != COMMANDS and not f.rows:
                    by_name[f.name] = f
            if any(f.kind == COMMANDS for f in self.block.fields):
                by_name.update(COMMAND_FIELDS)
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
        return rows if rows and not line.value.startswith("<") else None


def _command_field(name: str, code: str) -> Field:
    parts = code.lstrip("^")
    if name.startswith("Play"):
        labels = ("Frame", "File", "Volume", "Pitch") if name == "Play" else ("Frame", "Volume", "Pitch")
    else:
        labels = ("Frame", "Duration", "Value", "Easing") if name.startswith("Move") else ("Frame", "Value")
    refs = tuple("=Interpolation" if p == "E" else None for p in parts)
    return Field(name, code, refs, labels=labels)


COMMAND_FIELDS = {name: _command_field(name, code) for name, code in anim.COMMANDS.items()}

F = Field
BGM, ME, CHARSET = ("file:Audio/BGM",), ("file:Audio/ME",), ("file:Graphics/Characters",)
STATS = ("HP", "Attack", "Defense", "Speed", "Sp. Atk", "Sp. Def")
FLAGS_FIELD = F("Flags", "*s", tip="Comma-separated flags.")
TRAINER_ID = F("ID", "esU", ("trainer_types", None, None), labels=("Trainer type", "Name", "Version"))
FORM_HINT = "Species and form number, e.g. PIKACHU,1"

ITEMS = Spec("items", "Items", (
    F("Name", "s", tip="Name shown in the game.", default="Unnamed"),
    F("NamePlural", "s", tip="Plural form of the name.", default="Unnamed"),
    F("PortionName", "s", tip='Name for one portion, e.g. "bag of Stardust".'),
    F("PortionNamePlural", "s", tip='Plural portion name, e.g. "bags of Stardust".'),
    F("Pocket", "y", ("@BagPocket",), "Bag pocket the item goes in."),
    F("Price", "u", tip="Buying price.", default="0"),
    F("SellPrice", "u", tip="Selling price. By default it is worked out from Price."),
    F("BPPrice", "u", tip="Price in Battle Points.", default="1"),
    F("FieldUse", "e", ("=FieldUse",), "How the item is used outside battle."),
    F("BattleUse", "e", ("=BattleUse",), "How the item is used in battle."),
    FLAGS_FIELD,
    F("Consumable", "b", tip="Whether using the item uses it up."),
    F("ShowQuantity", "b", tip="Whether the Bag shows how many there are."),
    F("Move", "e", ("moves",), "Move taught by a TM, HM or TR."),
    F("Description", "q", tip="In v22, machines without a description use the move's."),
))

MOVES = Spec("moves", "Moves", (
    F("Name", "s", default="Unnamed"),
    F("Type", "e", ("types",)),
    F("Category", "e", ("=Category",), default="Status"),
    F("Power", "u", tip="Base damage. 1 means it is worked out in the move's code.", default="0"),
    F("Accuracy", "u", tip="0 means the move never misses.", default="100"),
    F("TotalPP", "u", default="5"),
    F("Target", "e", ("@Target",), default="None"),
    F("Priority", "i", default="0"),
    F("FunctionCode", "s", ("functions",), "Which effect the move has.", default="None"),
    FLAGS_FIELD,
    F("EffectChance", "u", default="0"),
    F("Description", "q", default="???"),
))

_SPECIES = {f.name: f for f in (
    F("Name", "s", default="Unnamed"),
    F("FormName", "q", force_kind=TEXT),
    F("PokedexForm", "u", tip="Form shown in the Pokédex instead of this one."),
    F("MegaStone", "e", ("items",)),
    F("MegaMove", "e", ("moves",)),
    F("UnmegaForm", "u", tip="Form it goes back to after Mega Evolving."),
    F("MegaMessage", "u"),
    F("Types", "*e", ("types",)),
    F("BaseStats", "vvvvvv", labels=STATS),
    F("GenderRatio", "e", ("@GenderRatio",), default="Female50Percent"),
    F("GrowthRate", "e", ("@GrowthRate",), default="Medium"),
    F("BaseExp", "v", default="100"),
    F("EVs", "*ev", ("@Stat", None), "EVs gained by defeating it.", labels=("Stat", "Amount")),
    F("CatchRate", "u", default="255"),
    F("Happiness", "u", default="70"),
    F("Abilities", "*e", ("abilities",)),
    F("HiddenAbilities", "*e", ("abilities",)),
    F("Moves", "*ie", (None, "moves"), "Level-up moves. Level 0 = learned on evolving.",
      labels=("Level", "Move")),
    F("TutorMoves", "*e", ("moves",)),
    F("EggMoves", "*e", ("moves",)),
    F("EggGroups", "*e", ("@EggGroup",), default="Undiscovered"),
    F("HatchSteps", "v", default="1"),
    F("Incense", "e", ("items",)),
    F("Offspring", "*e", ("pokemon",)),
    F("Height", "f", tip="In metres."),
    F("Weight", "f", tip="In kilograms."),
    F("Color", "e", ("@BodyColor",)),
    F("Shape", "e", ("@BodyShape",)),
    F("Habitat", "e", ("@Habitat",)),
    F("Category", "s", default="???"),
    F("Pokedex", "q", default="???"),
    F("Generation", "i"),
    FLAGS_FIELD,
    F("WildItemCommon", "*e", ("items",)),
    F("WildItemUncommon", "*e", ("items",)),
    F("WildItemRare", "*e", ("items",)),
    F("Evolutions", "*ees", ("pokemon", "@Evolution", "evo"), "Older one-line format.",
      labels=("Species", "Method", "Parameter")),
    F("Evolution", "^eeS", ("pokemon", "@Evolution", "evo"), labels=("Species", "Method", "Parameter")),
)}
_FORM_ONLY = ("PokedexForm", "MegaStone", "MegaMove", "UnmegaForm", "MegaMessage")
_BASE_ONLY = ("Name", "GenderRatio", "GrowthRate", "Incense")


def _form_field(f: Field) -> Field:
    default = "" if f.name in _FORM_ONLY or f.name == "FormName" else "same as the base form"
    return Field(f.name, f.code, f.refs, f.tip, default, f.labels, f.force_kind)


POKEMON = Spec("pokemon", "Pokémon", tuple(f for n, f in _SPECIES.items() if n not in _FORM_ONLY),
               id_hint="Letters, digits and _ only, e.g. PIKACHU")
POKEMON_FORMS = Spec("pokemon_forms", "Pokémon forms",
                     tuple(_form_field(f) for n, f in _SPECIES.items() if n not in _BASE_ONLY),
                     F("ID", "ev", ("pokemon", None), labels=("Species", "Form")), FORM_HINT)
_XY = ("X", "Y")
POKEMON_METRICS = Spec("pokemon_metrics", "Sprite metrics", (
    F("BackSprite", "ii", labels=_XY, default="0,0"),
    F("FrontSprite", "ii", labels=_XY, default="0,0"),
    F("FrontSpriteAltitude", "i", default="0"),
    F("ShadowX", "i", default="0"),
    F("ShadowSize", "u", default="2"),
), F("ID", "eV", ("pokemon", None), labels=("Species", "Form")), "Species, or species and form, e.g. PIKACHU,1")
SHADOW_POKEMON = Spec("shadow_pokemon", "Shadow Pokémon", (
    F("GaugeSize", "v"), F("Moves", "*e", ("moves",)), FLAGS_FIELD,
), F("ID", "eV", ("pokemon", None), labels=("Species", "Form")), "Species, or species and form, e.g. PIKACHU,1")

ABILITIES = Spec("abilities", "Abilities", (
    F("Name", "s", default="Unnamed"), F("Description", "q", default="???"), FLAGS_FIELD,
), id_hint="Letters, digits and _ only, e.g. LEVITATE")
TYPES = Spec("types", "Types", (
    F("Name", "s", default="Unnamed"),
    F("IconPosition", "u", tip="Row in the type icons picture.", default="0"),
    F("IsSpecialType", "b", default="false"),
    F("IsPseudoType", "b", default="false"),
    F("Weaknesses", "*m", ("types",), "Types that are super effective against it."),
    F("Resistances", "*m", ("types",), "Types that are not very effective against it."),
    F("Immunities", "*m", ("types",), "Types that don't affect it."),
    FLAGS_FIELD,
), id_hint="Letters, digits and _ only, e.g. FIRE")

TRAINERS = Spec("trainers", "Trainers", (
    F("Items", "*e", ("items",), "Items the trainer can use in battle."),
    F("LoseText", "q", default="..."),
), TRAINER_ID, "Trainer type, name and optional version, e.g. CAMPER,Liam,1", block=Block(
    "Pokémon", F("Pokemon", "ev", ("pokemon", None), labels=("Species", "Level")), (
        F("Form", "u"),
        F("Name", "s", tip="Nickname."),
        F("Moves", "*e", ("moves",)),
        F("Ability", "e", ("abilities",)),
        F("AbilityIndex", "u"),
        F("Item", "e", ("items",)),
        F("Gender", "e", ("=PokemonGender",)),
        F("Nature", "e", ("@Nature",)),
        F("IV", "uUUUUU", labels=STATS, tip="One number is used for every stat."),
        F("EV", "uUUUUU", labels=STATS, tip="One number is used for every stat."),
        F("Happiness", "u"),
        F("Shiny", "b", default="false"),
        F("SuperShiny", "b", default="false"),
        F("Shadow", "b", default="false"),
        F("Ball", "e", ("items",)),
    )), strict_comments=False)
TRAINER_TYPES = Spec("trainer_types", "Trainer types", (
    F("Name", "s", default="Unnamed"),
    F("Gender", "e", ("=TrainerGender",), default="Unknown"),
    F("BaseMoney", "u", default="30"),
    F("SkillLevel", "u", tip="How clever the trainer is. Default: same as BaseMoney."),
    F("PokeBall", "e", ("items",)),
    FLAGS_FIELD,
    F("IntroBGM", "s", BGM), F("BattleBGM", "s", BGM), F("VictoryBGM", "s", BGM),
), id_hint="Letters, digits and _ only, e.g. CAMPER")

ENCOUNTERS = Spec("encounters", "Encounters", (), F("ID", "vU", ("map", None), labels=("Map", "Version")),
                  "Map number and optional version, e.g. 005 or 005,1", block=Block(
    "Encounter types", F("Type", "eU", ("@EncounterType", None), labels=("Type", "Step chance")), (
        F("Slots", "^vevV", (None, "pokemon", None, None), rows=True,
          labels=("Chance", "Species", "Min. level", "Max. level")),
    ), style="bare"), strict_comments=False)
BERRY_PLANTS = Spec("berry_plants", "Berry plants", (
    F("HoursPerStage", "v", default="3"),
    F("DryingPerHour", "u", default="15"),
    F("Yield", "uv", labels=("Minimum", "Maximum"), default="2,5"),
), F("ID", "m", ("items",)), "ID of the berry item, e.g. ORANBERRY")
RIBBONS = Spec("ribbons", "Ribbons", (
    F("Name", "s", default="Unnamed"), F("IconPosition", "u", default="0"),
    F("Description", "q", default="???"), FLAGS_FIELD,
), id_hint="Letters, digits and _ only, e.g. CHAMPION")

_MUSIC = (F("WildBattleBGM", "s", BGM), F("TrainerBattleBGM", "s", BGM), F("WildVictoryBGM", "s", BGM),
          F("TrainerVictoryBGM", "s", BGM), F("WildCaptureME", "s", ME))
_SPOT = ("Map", "X", "Y")
MAP_METADATA = Spec("map_metadata", "Map metadata", (
    F("Name", "s", tip="Default: the map's name in RPG Maker XP."),
    F("MapPosition", "uuu", labels=("Region", "X", "Y"), tip="Position on the Town Map."),
    F("MapSize", "us", labels=("Width", "Squares (1/0)")),
    F("Outdoor", "b", default="false"), F("ShowArea", "b", default="false"),
    F("LocationSign", "s"),
    F("Bicycle", "b", tip="Default: same as Outdoor."), F("BicycleAlways", "b", default="false"),
    F("Weather", "eu", ("@Weather", None), labels=("Weather", "Chance %")),
    F("NoReflections", "b", default="false"), F("StillReflections", "b", default="false"),
    F("DiveMap", "v", ("map",)),
    F("HealingSpot", "vuu", ("map", None, None), labels=_SPOT),
    F("DarkMap", "b", default="false"), F("SafariMap", "b", default="false"),
    F("Dungeon", "b", default="false"), F("SnapEdges", "b", default="false"),
    F("BattleBack", "s"),
    F("Environment", "e", ("@Environment",)),
    *_MUSIC, FLAGS_FIELD,
), F("ID", "u"), "Map number, e.g. 005")
MAP_CONNECTIONS = Spec("map_connections", "Map connections", (
    F("Map 1", "i", ("map",)), F("Side 1", "y", ("=Side",)), F("Offset 1", "i"),
    F("Map 2", "i", ("map",)), F("Side 2", "y", ("=Side",)), F("Offset 2", "i"),
), F("ID", "q"), unique=False, separator=",", strict_comments=False)
TOWN_MAP = Spec("town_map", "Town map", (
    F("Name", "s", default="???"),
    F("Filename", "s", ("file:Graphics/UI/Town Map",), "Picture of the region."),
    F("Margins", "uu", labels=("Left/right", "Top/bottom"), default="0,0"),
    F("PointSize", "vv", labels=("Width", "Height"), default="16,16"),
    F("Size", "vv", labels=("Width", "Height"), default="30,20"),
    FLAGS_FIELD,
), F("ID", "u"), "Region number, e.g. 0", block=Block(
    "Points", F("Point", "uusSUUUU", labels=("X", "Y", "Name", "Description", "Fly map", "Fly X",
                                             "Fly Y", "Switch"), shown=3), (
        F("Image", "s"),
        F("Description", "q", tip=r"Use \n for a new line."),
        F("FlySpot", "vuu", ("map", None, None), labels=_SPOT),
        F("HideFlyIcon", "b", default="false"),
        F("FlyIconOffset", "ii", labels=_XY, default="0,0"),
        F("Switch", "v", tip="Game Switch that must be ON for the point to show."),
    )), strict_comments=False)
METADATA = Spec("metadata", "Metadata", (
    F("StartMoney", "u", default="3000", when="global"),
    F("StartItemStorage", "*e", ("items",), "Items in the PC at the start.", when="global"),
    F("Home", "vuuu", ("map", None, None, None), "Where you go after losing without a healing spot.",
      labels=("Map", "X", "Y", "Direction")),
    F("StorageCreator", "s", when="global"),
    *(Field(f.name, f.code, f.refs, when="global") for f in
      (*_MUSIC, F("SurfBGM", "s", BGM), F("BicycleBGM", "s", BGM))),
    F("TrainerType", "e", ("trainer_types",), when="player"),
    *(F(n, "s", CHARSET, when="player") for n in (
        "WalkCharset", "RunCharset", "CycleCharset", "SurfCharset", "DiveCharset", "FishCharset",
        "SurfFishCharset")),
), F("ID", "u"), "0 = global settings, 1 and up = player characters")
REGIONAL_DEXES = Spec("regional_dexes", "Regional Dexes", (
    F("Species", "^*e", ("pokemon",), "Each row is one line of the file, e.g. an evolution family.",
      rows=True, labels=("Species (comma-separated)",)),
), F("ID", "u"), "Dex number, e.g. 0", strict_comments=False)
PHONE = Spec("phone", "Phone", tuple(
    F(n, "^q", labels=("Message",)) for n in (
        "Intro", "IntroMorning", "IntroAfternoon", "IntroEvening", "Body", "Body1", "Body2",
        "BattleRequest", "BattleRemind", "End")),
    TRAINER_ID, "Default, or a trainer, e.g. CAMPER,Liam,1")
DUNGEON_TILESETS = Spec("dungeon_tilesets", "Dungeon tilesets", (
    F("Autotile", "^um", labels=("Autotile", "Used for")), F("Tile", "^um", labels=("Tile", "Used for")),
    *(F(n, "b", default="false") for n in (
        "SnapToLargeGrid", "LargeVoidTiles", "LargeWallTiles", "LargeFloorTiles", "DoubleWalls",
        "FloorPatchUnderWalls")),
    F("ThinNorthWallOffset", "i", default="0"), FLAGS_FIELD,
), F("ID", "u"), "Tileset number, e.g. 23")
_WH = ("Width", "Height")
DUNGEON_PARAMETERS = Spec("dungeon_parameters", "Dungeon parameters", (
    F("DungeonSize", "vv", labels=_WH), F("CellSize", "vv", labels=_WH),
    F("MinRoomSize", "vv", labels=_WH), F("MaxRoomSize", "vv", labels=_WH),
    F("CorridorWidth", "v", default="2"), F("ShiftCorridors", "b", default="false"),
    F("NodeLayout", "m", default="full"), F("RoomLayout", "m", default="full"),
    F("RoomChance", "v", default="70"), F("ExtraConnections", "u", default="2"),
    F("FloorPatches", "vvu", labels=("Radius", "Chance", "Smooth rate")),
    F("FloorDecorations", "uu", labels=("Per small", "Per large")),
    F("VoidDecorations", "uu", labels=("Per small", "Per large")),
    F("RNGSeed", "u"), FLAGS_FIELD,
), F("ID", "mV", labels=("Area", "Version")), "Area and optional version, e.g. cave or cave,1")
FACILITY_LISTS = Spec("battle_facility_lists", "Battle facilities", (
    F("Trainers", "s", ("file:PBS",)), F("Pokemon", "s", ("file:PBS",)),
    F("Challenges", "*s", tip="Comma-separated challenge IDs."),
), F("ID", "s"), "DefaultTrainerList or TrainerList", unique=False)
FACILITY_TRAINERS = Spec("facility_trainers", "Facility trainers", (
    F("Type", "e", ("trainer_types",)), F("Name", "s"),
    F("BeginSpeech", "s", force_kind=LONGTEXT), F("EndSpeechWin", "s", force_kind=LONGTEXT),
    F("EndSpeechLose", "s", force_kind=LONGTEXT),
    F("PokemonNos", "*u", tip="Line numbers in the matching facility Pokémon file, starting at 0."),
), F("ID", "s"), "Any label, e.g. 051", unique=False)
FACILITY_POKEMON = Spec("facility_pokemon", "Facility Pokémon", (
    F("Species", "e", ("pokemon",)), F("Item", "E", ("items",)), F("Nature", "e", ("@Nature",)),
    F("EVs", "*e", ("=FacilityStat",), "Stats that share the EVs."), F("Moves", "*e", ("moves",)),
), F("ID", "q"), unique=False, separator=";")
ANIMATIONS = Spec("animations", "Animations", (
    F("Name", "q", force_kind=TEXT),
    F("NoUser", "b", default="false"), F("NoTarget", "b", default="false"),
    F("Ignore", "b", default="false", tip="The animation can't be played in battle."),
    F("HidesDataBoxes", "b", default="false"), F("FPS", "v", default="20"),
    F("Scripts", "*s"), F("Credit", "q", force_kind=TEXT),
), F("ID", "esU", ("=AnimationType", None, None), labels=("Type", "Name", "Version")),
    "Type, move or name, and optional hit number, e.g. Move,TACKLE", block=Block(
    "Particles", F("Particle", "s"), (
        F("Focus", "e", ("=Focus",)), F("PolarCoordinates", "b", default="false"),
        F("Graphic", "s", ("file:Graphics/Battle animations",)),
        F("MaskGraphic", "s", ("file:Graphics/Battle animations",)),
        F("TiledGraphic", "b", default="false"), F("SecondLayer", "b", default="false"),
        F("FoeInvertX", "b", default="false"), F("FoeInvertY", "b", default="false"),
        F("FoeInvertZ", "b", default="false"), F("FoeFlip", "b", default="false"),
        F("InitialAngle", "e", ("=InitialAngle",)), F("RandomAngleRange", "u"),
        F("RandomInvertAngle", "b", default="false"), F("RandomInvertFlip", "b", default="false"),
        F("RandomFrameMax", "u"),
        F("Emitter", "e", ("=Emitter",)), F("EmitterRate", "v"), F("EmitterIntensity", "v"),
        F("EmitterPositionPolarCoordinates", "b", default="false"),
        F("EmitterSpawnPolarCoordinates", "b", default="false"),
        F("Commands", "^qq", force_kind=COMMANDS, labels=("Command", "Values")),
    ), style="angle"), strict_comments=False)
OTHER = Spec("other", "Other files", id_field=F("ID", "s"), id_hint="Section name", unique=False,
             strict_comments=False)

SPECS = {s.kind: s for s in (
    ITEMS, MOVES, POKEMON, POKEMON_FORMS, POKEMON_METRICS, SHADOW_POKEMON, ABILITIES, TYPES, TRAINERS,
    TRAINER_TYPES, ENCOUNTERS, BERRY_PLANTS, RIBBONS, MAP_METADATA, MAP_CONNECTIONS, TOWN_MAP, METADATA,
    REGIONAL_DEXES, PHONE, DUNGEON_TILESETS, DUNGEON_PARAMETERS, FACILITY_LISTS, FACILITY_TRAINERS,
    FACILITY_POKEMON, ANIMATIONS, OTHER)}

ITEM_FLAGS = ("KeyItem", "PokeBall", "SnagBall", "Berry", "Mail", "IconMail", "Scent",
              "EvolutionStone", "Fossil", "Apricorn", "TypeGem", "Mulch",
              "MegaStone", "MegaRing", "Repel", "CannotDeposit")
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
