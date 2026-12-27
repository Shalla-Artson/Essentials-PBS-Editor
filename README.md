# PBS Editor for Pokémon Essentials v22

Edits the PBS files of a project, one tab per kind of file. Hover over the **?** on a tab (or press F1)
for a legend of its properties, flags and choices.

Not included: pokemon_metrics, map_metadata, map_connections, town_map, metadata, dungeon_parameters and
Animations. Those files are left as they are, except that renaming an ID also updates it in
pokemon_metrics and metadata.

## Run (Python 3.10+)

    pip install -r requirements.txt
    python main.py sample_pbs

Open your **game folder** (not just PBS), so that `Data/Scripts.rxdata` can be read for the
dropdowns. The scripts are never changed.

## Build the .exe

On Windows, run `build.bat`. The result is `dist\PBSEditor.exe`.

## Test

    pip install pytest
    python -m pytest

Set the environment variable `PBS_DIR` to a real PBS folder to also run the round-trip test on it.

## Behaviour

- Lines you don't edit are written back byte for byte, including comments, blank lines, BOM and line endings.
- Every save keeps the previous version of a file as `<file>.txt.bak`.
- Clearing a field removes its line. A trailing comment on that line is kept as its own line.
- Deleting an entry removes any comments between its properties; headings above it are kept.
- Check boxes have three states: true, false, and default (the property isn't in the file).
- Table sorting only affects the view. Click a header a third time to return to file order.
- Undo works per file. Renaming an ID can update all other files, as one undo step in each.
- Subfolders such as `PBS/Gen 5 backup` aren't shown, as the game ignores them. Open one directly to edit it.

## Layout

- `pbs_editor/document.py`: lossless parser and writer
- `pbs_editor/schema.py`: every file's fields, using Essentials' own schema codes. Add new properties here.
- `pbs_editor/access.py`: reads and writes those fields, including blocks such as a trainer's Pokémon
- `pbs_editor/references.py`: links between files (dropdowns, "Used by", renaming)
- `pbs_editor/validation.py`: checks shown under Problems
- `pbs_editor/game_scripts.py`: reads lists of IDs from the game's scripts
- `pbs_editor/builtin_data.py`: stock v22 values
- `pbs_editor/help_data.py`, `help.py`: texts and layout of the ? help. Property descriptions are the `tip`s in `schema.py`.
- `pbs_editor/workspace.py`, `state.py`: open files, edits and undo
- `pbs_editor/ui/`: PyQt6 interface
