# Project notes (hand-off for a new session)

Paste this file into a new chat and attach pbs_editor.zip to carry on.

## Goal
Windows .exe editor (Python, PyQt6, PyInstaller) for Pokémon Essentials v22 PBS files.
Later: help with RPG Maker XP Ruby scripts and plugins for Essentials v22.

## Done
- One tab per kind of PBS file (17 tabs in the user's project), each with a ? that shows a legend.
- Removed at the user's request: sprite metrics, map metadata, map connections, town map, metadata,
  dungeon parameters, animations. pokemon_metrics, map_metadata and metadata are still read in the
  background (specs with tab=False) for map names, "Used by" and renaming.
- Unedited lines are written back byte for byte; .bak file on every save.
- Dropdowns from the PBS files and Data/Scripts.rxdata; undo per file; Save / Save all.
- Renaming an ID can update every PBS file that uses it.
- Problems panel with most of the v22 compiler's checks.
- main.py show_error: unexpected errors show a window instead of closing the app.
- See README.md for behaviour, code layout, running, building and testing.

## Facts checked in the user's real v22 scripts
- Pocket is an ID from GameData::BagPocket (Items, Medicine, HeldItems...), not a number.
- Default sell price = Price / ITEM_SELL_PRICE_DIVISOR (4 with Gen 9 mechanics, otherwise 2).
- "#" starts a comment anywhere in a line. Most files reject comments with a space before the "#".
- Unquoted commas cut off text fields such as Name.
- Species forms can be written as SHELLOS_1.
- Facility trainers refer to facility Pokémon by line number, starting at 0.
- The wiki is partly outdated for v22; trust the game's scripts over it.

## Not tested yet
- Whether the tabbed version's .exe builds and runs on Windows (a Linux build ran).
- Compiling edited files in the game itself (Debug mode).
- The show_error window has no automated test.

## Ideas, not started
- Error log file, recovery copies of unsaved changes, pause in build.bat on failure,
  and a test for the error window (offered; the user hasn't answered yet).
- Support for properties added by plugins (now kept, but shown as "Unknown property").
- Renaming doesn't touch map events, scripts or image file names.

## Found in the user's battle_tower_pokemon.txt
- STICK should be LEEK (Farfetch'd); VICEGRIP should be VISEGRIP (Crawdaunt).
