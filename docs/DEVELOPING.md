# Developing GS Map Editor

How to run, build, test and update the editor, and how its features work inside. To learn how to use it, read the [README](../README.md).

## Running from source

Needs Python 3 with Pillow, and an alchemy checkout that has been built.

```sh
python3 server.py                  # alchemy at ~/gs_project/alchemy-port
python3 server.py --root /path/to/alchemy --port 8765
# open http://127.0.0.1:8765/
```

### Desktop app (macOS)

`GS Map Editor.app` is the editor in its own window, for players who never open a terminal.

```sh
python3 -m venv .venv && .venv/bin/pip install pywebview pyinstaller pillow
python3 packaging/build_toolchain.py                          # GBA binutils + libpng, ~10 min, once
.venv/bin/python packaging/make_icon.py                       # packaging/icon.icns
.venv/bin/pyinstaller --noconfirm packaging/gsmapedit.spec    # -> dist/GS Map Editor.app
python3 packaging/make_dmg.py                                 # -> dist/GS-Map-Editor-<version>-<chip>.dmg
python3 packaging/sign_and_notarize.py --identity "Developer ID Application: …"   # needs an Apple Developer account
.venv/bin/python desktop.py                                   # or run it without packaging
```

The app carries its own build tools (`packaging/toolchain`, 15 MB): GNU binutils for the GBA, a static libpng, and a small `libpng-config` stand-in that answers alchemy's `tools/Makefile`. They're built from pinned, checksummed sources and need nothing but macOS. With them, players need only Apple's free developer tools; Homebrew is used only by a build without the toolchain. `GSMAP_NO_BREW=1` hides Homebrew, to prove a build doesn't need it.

On first run it shows a setup checklist (`static/setup.html`, `gsmap/setup.py`). Each step is checked, never assumed, and long steps show their log live:
1. Apple's developer tools (opens Apple's installer).
2. The build tools: included with the app. A build without them falls back to Homebrew and the packages from alchemy's INSTALL.md, checked by what the build uses rather than by formula names.
3. The game source: download alchemy (pinned to the commit this editor was tested with) into `~/Documents/GSMapEditor/` (no spaces: the build can't handle them), or choose an existing checkout.
4. `make bootstrap` (the game's compilers, built once from the sources in alchemy's `alchemy-gcc` submodule, with no download), then a first `make tbs-en`.

After that, the app opens straight into the editor. Settings live in `~/Library/Application Support/GS Map Editor/`. The app holds no game data: the game is built from alchemy's source on the player's Mac. Both of its servers listen on this machine only, behind a random token. `desktop.py --no-window` prints their addresses, for testing.

### Linux and Windows (WSL)

On Linux the editor runs from source and opens in the browser: `python3 desktop.py` (needs `python3-pil`) shows the same setup checklist, with the apt packages from alchemy's INSTALL.md in place of Homebrew. Installing them needs `sudo`, so the checklist shows the command rather than running it. Settings go in `~/.config/gs-map-editor`, the build cache in `~/.cache/gs-map-editor`, and the game source and exports in `~/GSMapEditor`. On Windows (WSL), exports and patched games go in Windows' Documents\\GSMapEditor instead, and **I already have a copy** opens Windows' folder dialog through PowerShell; on other Linux it uses zenity when installed, and asks for a typed path otherwise. What differs by system (folders, opening a link, mGBA, showing a file) is in `gsmap/host.py`.

Windows runs the same Linux editor inside WSL, which is also the only way alchemy builds on Windows:
- `windows/Install-GS-Map-Editor.cmd`, which a release carries with its tag filled in, turns on WSL and installs Ubuntu if needed (administrator rights, perhaps a restart), runs `windows/setup-in-wsl.sh` inside Ubuntu at that tag, and adds Start menu and desktop shortcuts to `wsl.exe … gs-map-editor`.
- The editor opens in the Windows browser through WSL's localhost forwarding. Play starts the Windows mGBA from `Program Files\mGBA`, given the game's `\\wsl.localhost\…` path. The game builds in Ubuntu's own disk, since a build on `/mnt/c` is many times slower.
- The pages show Ctrl and Alt in place of ⌘ and ⌥ on any system but a Mac (`localWords` in `static/common.js`).

`.github/workflows/linux.yml` checks this on GitHub's Ubuntu machines at every push: `setup-in-wsl.sh` installs the editor, `tests/setup_flow.py` goes through first-run setup through the installed command, the build must match `rom.sha1`, and the round-trip, edit, placement, feature and safety tests run on that checkout. The Windows half (the `.cmd`, WSL's install, the shortcut, Windows mGBA) has no automatic test: it needs a Windows PC.

### Releasing

Releases are built by GitHub, on its Macs, by `.github/workflows/release.yml`: one disk image for Apple Silicon (`macos-15`) and one for Intel (`macos-15-intel`). Each job builds the toolchain and the app, checks both are for its chip, runs `packaging/smoke_test.py` (the app starts, finds its tools and names the pin) and makes the `.dmg`.

1. Set the version in `packaging/gsmapedit.spec` (`CFBundleShortVersionString`).
2. Write the notes players read in `docs/releases/v<version>.md`.
3. Commit, then `git tag v<version> && git push origin v<version>`. The workflow publishes a pre-release with both images, even if one chip's job fails.

**Run workflow** on the Actions page builds the images without releasing. The images aren't signed: the README's "Opening it the first time" says how players get past Gatekeeper, and `packaging/sign_and_notarize.py` takes over once there's a Developer ID.

## How each feature works

Local maps, The Broken Seal, English edition. For how to use these, see the [README](../README.md).

- **View:** all 182 maps, with correct tilesets and placeholders, per-layer toggles and opacity, collision and height overlays. A layer the place's blend script fades (a torch's glow) is drawn at the script's average strength, added over what's below (`Project.blend`); brightness fades and the flicker over time aren't drawn. While Paint is on that layer it's drawn in full.
- **Paint:** blocks, collision and height, with ⌥-click eyedropper and undo/redo. Saves are byte-exact for anything unedited.
  - Walkability and Height draw every sheet of the grid the party can walk on together: the Ground layer's window and the window of each layer a square's layer marker (block bits 12–13) moves the party onto, such as a bridge. Red stripes mark where two sheets' ground shows on one spot; a click there changes the upper one, or the one picked there last, and Shift-click the other.
  - **Painting on** picks Ground, Middle or Overhead for walkability and height, so a place can hold up to two paths over its ground. On Middle or Overhead a square gets its height or walkability on that layer, and the landings, layer markers on and off, and side walls follow from whichever lower layer is within a step, in the same Undo step. **Erase its squares instead** takes squares off. A layer whose window shares squares with another can't hold a path. Fill doesn't make bridges.
- **Stamp** (S): drag a rectangle to copy an area, then click to paste it, here or in another map with the same block set (Vale ↔ Debug · Sandbox).
  - The copy carries all three layers plus walkability and height.
  - **Objects only** pastes just the trees and other objects, not the ground under them (a colour test against each layer's background block).
  - A paste is one undo step. The clipboard survives switching maps and reloading the page. Esc goes back to copying.
  - Maps with a different block set refuse the paste, since every block number would draw the wrong tile.
- **Import image** (maps whose tile set no other map uses: 27 of the 182 in a stock checkout, plus the Debug · Sandbox): pick a PNG and a layer and see a preview, then **Add to tile set**. The new blocks land on the Stamp clipboard, ready to click into place.
  - The importer cuts the image into 8×8 tiles and matches its colours to one of the map's 14 palette rows (each tile picks its own row only if no single row fits). Index 0 is transparent.
  - Tiles already in the sheets, mirrored ones included, are reused.
  - New tiles go into blank space first. Then come tiles used only by blocks the map never places. Those blocks are *retired* (hidden from the palette, refused by Stamp) and listed in alchemy's `games/tbs/src/mod/tilesets.json`.
  - The preview shows the colours the game will draw, plus how much room is left.
- **Events** (E): everything that happens in a scene, in words, for the story stage you pick:
  - **People:** "🗨 Garet: “Ever since the tremors started…”", Mind Read thoughts, and scripts with their own description ("Asks about the mayor before departure, or the tremors after returning").
  - **Spots:** signs (read with A), step messages, searches and what they find.
  - **Exit areas:** boxes that act as doors, drawn on the map. Change where they lead, or remove them.
  - Click a person to see their events and **make them say something** (or add a line for a story moment). Click any spot to **add a sign**, **a step message** or **a person**.
  - **Change words** opens a writer with live dialogue-box previews: type normally, and a blank line starts a new box. **When…** sets "always", "only once <story flag> is set" or "only while it isn't", with flags by name.
  - New lines are added to `en.po` in an editor-owned block. The game's own lines are never rewritten: changing what someone says points them at a new line. Text the game's font can't draw is refused before the build.
  - When a scene shares its people and events with others (the sandbox and the debug hub do), the panel says so.
- **Doors** (D): every door shows on the map with where it leads ("→ Vale Home"); ones that lead nowhere show red.
  - Click a door, then **Change where it leads…**: pick a place, then click an arrival point on its map.
  - Click any other spot and **Make a door here…** to add a door to anywhere in the game. **Remove door** turns all of a door's cells back into ground.
  - Doors opened by scene scripts (most of Vale's) are found too, by reading which exit the script asks for. Their destination can change; the script stays.
  - A door changes in every story stage of the scene, through exit and event overrides. Scene `.c` files are untouched.
- **Chests** (K): click an empty spot, pick an item (with its icon) or an amount of coins, and **Add chest**. Click a chest to change what's inside or remove it.
  - One action writes everything a chest needs: the marker, the cell's collision code, a `SEARCH(SEARCH_CHEST)` event in the scene's event table (as an override, so scene `.c` files stay untouched) and a fresh "opened" flag from the free chest range.
  - The code is one no event table of the map's scenes uses, and no map sharing those tables has in its collision, so nothing else becomes searchable. The game places at most 10 chests and Psynergy Stones per scene; other search spots don't count.
  - A chest is a row of the map's `spots.tsv` (column, row, code); rows for other editions are kept as they are. In checkouts before 9bf56b6993 it's a `treasure_spot` line in the map's `map.inc`, in the English edition's part of the file.
- **Chests and Psynergy stones:** drag to move. The marker row and both cells' collision codes update together, and saves that break the marker/collision rule are refused.
- **Scene tables:** for every scene using the map, pick a table.
  - Entrances and NPCs show on the map; drag them with the Move people tool (P).
  - Exits are edited as a list (kind, target scene, entrance, flag), with a check that the target entrance exists.
- **Connections:** any place in the middle, with every place that leads to it on the left and everywhere it leads on the right (door, scripted door or scene event, and the arrival point). Click a place to move there; **Open** jumps to the door in the editor.
- **Check:** looks over every map for problems your changes would cause in the game and says them in plain words, each with a fix and a **Show** button that opens the spot:
  - doors that lead nowhere, or to an arrival point that doesn't exist;
  - chests that can't be opened, have nothing defined, refill because of a temporary flag, or share an "opened" flag;
  - more than 10 chests and Psynergy Stones in a scene; cells using missing or retired blocks;
  - edits to scene tables that no longer match the game source (after an alchemy update).
  - The original game has quirks of its own (115 today, e.g. 83 leftover doors). Each issue is also looked for in the unmodified game, and those are hidden unless you ask for them.
  - **Build** runs the check first and asks before building with problems.
- **World map** (top of the place list): the whole overworld, loaded as you scroll, with town and dungeon icons labelled by where they lead.
  - Overlays: walkability (blocked ground in red) and encounter regions, each named after the towns inside it ("Region 1 (Vale, Lunpa…)").
  - **Ground** / **Overlay**: paint blocks (⌥-click picks one up; recently used blocks stay at hand). **Regions**: paint encounter regions. Changes save as you paint; Undo takes the last stroke back and Redo puts it back. Cells are written into `map/world/blocks.tsv`, keeping each word's other fields.
  - **Towns**: drag an icon to move it. Its arrival points (where you appear on leaving the town) move with it, in every story stage that has the icon there. Click an icon or a blue step spot to change where it leads.
  - The snowy north is drawn with its own graphics set. The pause-screen map is a separate picture and doesn't follow edits.
- **Export mod…:** saves your mod as a small `.bps` patch, plus a readme for players, in `~/Documents/GSMapEditor/Exports/`.
  - The patch goes from the unmodified game to your build. The unmodified game is built once from the commit your mod starts from: in a separate folder via `git archive`, so your checkout is untouched. It's checked against alchemy's `rom.sha1`, so it equals the retail cartridge, and the patch applies to anyone's own dump.
  - Patches are BPS (Rom Patcher JS, Floating IPS, emulator soft-patching). Moved data becomes copies rather than new bytes. Every patch is applied once after writing, to check it reproduces your build exactly.
  - Export runs Check first. You share your changes, never the game.
- **Patcher…:** applies a mod's `.bps`, `.ips` or `.ups` patch and saves the game in `~/Documents/GSMapEditor/Patched/`, with **Play in mGBA** and **Show in Finder**.
  - Patch either the unmodified game this Mac built from source (no ROM needed) or your own ROM file. Your file is named from alchemy's `rom.sha1` ("Golden Sun (English)"), with a warning when it isn't an unmodified game.
  - BPS and UPS refuse the wrong game. IPS can't check, so the patcher says so.
  - Export can also write an `.ips` for older patchers. It's larger, because IPS can't record moved data (4.2 MB against 383 KB for the debug-room mod), and is checked the same way.
- **▶ Play:** one button: saves what's unsaved, runs Check, builds, and opens your game in mGBA, starting a fresh game at the place you're editing (from the world map page, on the world map). The start is written into a throwaway copy of the game; what you export has no trace of it. If the build fails you get a plain explanation, with the technical details folded away and a Copy button for bug reports. Build on its own is under Advanced.
- **Undo / Redo:** one pair of buttons for everything. Undo takes back unsaved painting first (the page's own stack), then saved actions newest first, whichever tool and place made them; a save turns the page's stack into one saved action. Every write goes through `server.py`'s `writing(label, where)`, a `gsmap/fsio.py` transaction that keeps the files' old contents as a history entry labelled with what and where ("adding a person", map `051`). `undo_last` puts an entry back and keeps what it replaced under `history/redo`; `redo_last` does the reverse; a new action clears `history/redo`. Both go through the journal, so a crash part way is finished on the next start. The last 30 of each are kept, under the support folder's `history/`.
- **Where people can stand** (`gsmap/walk.py`): the game's walking rules, from alchemy's field code: 8-pixel steps that need five probes clear, at most 8 pixels up and 12 down (`field_terrain.c`, `MapGrid_CheckCollision`), heights from each cell's shape by the sixteen terrain functions and `terrain_tables.c`, ledges, climbing spots and gaps, and talking within 32 pixels and 48 up or down. Slides are followed as `Leader_SlideOnIce` does, for any step trigger whose script slides. A square whose layer marker moves the party onto another layer is followed onto that layer's window (`field_actor_camera.c`), so the party walks over bridges and under them; off a bridge's own ground, that layer is followed only over the floor under it, so blank cells don't open walls. Unsaved layer-marker edits are sent along too. The party is followed on an 8-pixel lattice from every arrival point of the scene; a person blocks within 12 pixels (two radii of 8, less 2 each). `POST /api/map/<n>/walk` colours every square; `/walk/check` returns the problems with one spot, the nearest spot with none, and the shape edits that level a path to it (flat shapes the map already has). Unsaved shape and walkability edits are sent along, with any heights made in the editor and not yet saved (`shapes`, numbered after the table's own rows; Save adds the painted ones to `shapes.tsv`, at most 256). The cells a room's own code changes are followed too (`gsmap/scene_cells.py`): its `MapGrid_CopyCellAttributes` and `MapGrid_CopyCells` calls written in plain numbers or the source's named ones (an enum constant or `#define`), reached from the room's own trigger and placement tables and its branch of the overlay's start-up function (a test of which room is playing is decided, any other test counts both ways). A step counts if it can be taken before or after those copies; squares only the copies open are `later` (purple). On the changed map the walk stops on door and event squares and never enters a square that shows nothing (block 0), a copy counts once the party can reach its destination, and a part saved to spare ground and copied back changes nothing. Copies to a place worked out while playing (a pushed pillar) can't be followed. People other than the one checked aren't obstacles. Checked against the game: about 92% of the people Camelot placed are talkable by these rules, the rest being cutscene rooms and places opened by Psynergy. A built graph is reused while the place's walkability, heights and slides are unchanged (the 8 newest are kept), so other scenes of the same map and saves elsewhere don't rebuild it.
- **Reset place…:** puts a place back as the original game has it (Undo brings your version back). Scene tables other places share are left alone, and it says so.
- **Saving is all or nothing:** one action's files land together or not at all, every file is replaced in one step, and if the editor dies part way it finishes undoing on the next start.
- **Names:** places are listed by their in-game names ("Vale · Vale Home").
- **Walkability brushes:** named and colour-coded (Floor, Wall, Ledge, Ladder, Jump gap, Hazard, search spots, …).
- **Hover:** says what a cell does ("Exit → Vale", "Chest: Herb", "Scripted (probably a door to …)"). Where two or three layers' ground lies under the cursor, the status bar has a line per layer and marks the one a click changes; pressing or releasing Shift updates it without moving the mouse.
- **NPCs:** drawn as their sprites, listed by name.
- **Scene tables:** friendly names ("Arrival points: normal", "People: After Kalay").
- **Advanced checkbox:** brings back raw codes.
- **Links:** `?map=003&tool=points&kind=placements` opens straight to a place.
- **No shipped art or text:** item, place, character, sprite and flag names, item icons and sprite previews are all read at runtime from the player's own alchemy checkout. `gsmap/data` holds only the editor's own findings: preview frames, free chest flags, and what each walkability code does.

**How scene edits reach the game:** through one hook, without rewriting alchemy's scene files. See `docs/SPEC.md` and alchemy's `games/tbs/src/mod/README.md`.
- The editor stores edited copies of tables in alchemy's `games/tbs/src/mod/overrides.json` and generates `mod.c` from it.
- `MOD_SCENE_LOADED` in `Scene_LoadOverlay` (`system/main_routine.c`), which the editor adds to a plain checkout the first time it writes a scene edit, swaps in a wrapper that still runs each scene's own table-choosing logic.
- With no overrides, GSMOD is off and all six editions still build byte-identical.

Next stages are in the build plan in [`SPEC.md`](SPEC.md).

### Keeping up with alchemy

Everything the editor knows about alchemy's layout is in `gsmap/layout.py`. Since 9bf56b6993 a place is a folder of tables: `header.tsv`, `layers.tsv` and `contents.tsv` (which tables it uses, possibly another place's), the grid as `grid_picture.tsv`, `grid_behavior.tsv`, `grid_shape.tsv` and `grid_actors.tsv`, `cell_tiles.tsv`, `shapes.tsv` and `spots.tsv` (its chests). `map/maps.tsv` lists the folders, `map/resources.tsv` names each place's tile sheets, and `graphics/tileset/<set>/packed.tsv` gives the sheets' labels. Since alchemy a5babf8672 the scene list (`field/scenes.tsv`), the map list (`map/resources.tsv`) and The Lost Age's world map places (`field/world_map_places.tsv`) are tables whose columns are the old assembly macros' arguments in order; the build writes the `.s` files from them (ignored by git), so the editor reads the `.tsv` first and never needs a build to find a game (`layout.games`). A `.tsv` row's `edition` column (`ja`, `!ja`) is `layout.in_edition`. Since d35f847ff4 palettes are JASC-PAL text files (`palette.pal`: a header, the count, an `r g b` line per colour) rather than pictures; `gsmap/palfile.py` reads and writes either. Older checkouts still work: they keep `map.inc`, `map.txt` and `cell_pictures.tsv` (and before them `map.s` and `map/resources.c` or `map/maps.c`), and the loaders read either layout and write back the one they found. `layout.py` names the older files beside the new. The commit it's tested with is `ALCHEMY_PIN` in `gsmap/setup.py`. When you change it, update the version line in the README too, or the safety test fails. To try a new version:

1. `python3 -m gsmap.preflight path/to/alchemy` says in plain words what no longer matches. It runs at every start too, and stops there rather than drawing maps with the wrong tiles.
2. Build it, then `python3 tools/snapshot.py path/to/alchemy new.json` and `python3 tools/snapshot.py --compare old.json new.json` show every difference in what the editor reads. The two versions build the same game, so results should only change where you expect.
3. Run the tests below.

Moving an existing checkout to a new alchemy by hand is ordinary git: merge or check out the new commit, then `git submodule update --init --recursive alchemy-gcc`. Since `alchemy-gcc` 3a12774 (alchemy 2026-11-08), agbcc is plain files instead of a nested submodule, and in a checkout from before that the update stops with "untracked working tree files would be overwritten". Inside `alchemy-gcc`, run `git submodule deinit -f agbcc`, delete the `agbcc` folder and `.git/modules/agbcc` under alchemy-gcc's git folder, then update again. Delete `out/*/deps.mk` and `out/*/objects.mk` before the first build. On 2026-11-10 alchemy-gcc's newest commits were reworded and repinned, so a `git fetch` in an older checkout may end with "Errors during submodule fetch: alchemy-gcc" ("not our ref 8b1b6b4…"); the main fetch has still worked, and `git submodule update` then checks out the new pin. Setup's **Download** always makes a fresh clone, so players don't meet this.

Players get the same through **Update game source…** (`gsmap/update.py`), offered when their copy is one setup downloaded (alchemy's repository, no branch of its own, no merge in progress) and older than `ALCHEMY_PIN`. It saves everything they changed as one commit under `refs/gs-map-editor/before-update-<time>` without touching their files, fetches the pin, checks it out, and applies the saved changes with `cherry-pick --no-commit`, so git's three-way merge follows moved files. Left out of that and redone by the editor: every game's hook lines (`ensure_hook`), `mod.c` (`generate`) and the compiler submodule. In a copy from before 9bf56b6993, each changed map file is converted into the table files (`gsmap/legacy_maps.py`) in the folder of the same gMaps row in the new version, with chests merged row by row per edition (upstream renamed the places' folders and labels, which git can't follow). The notes on imported tile sets (`mod/tilesets.json`) move to their places' new names. The Lost Age's world map places are carried field by field (`_carry_places`), since the player's `world_map_places.s` became the new version's `world_map_places.tsv`: each field they changed, where the new version left it alone, and the icons they added, after the last row. Then it builds and runs preflight. Any failure puts the copy back exactly, uncommitted changes included, and the undo history is moved aside after a success because it names the old files.

### Two games

The editor works on one game at a time: `layout.select("tbs")` or `layout.select("tla")` rebinds every path in `gsmap/layout.py` (`games/tbs/...` or `games/tla/...`), the build target (`layout.EDITION`, `tbs-en` or `tla-en`) and the game's own numbers. Modules read `layout.NAME` when they run, never copying a path at import, and game differences live in `_bind`'s `if game == "tla":` blocks. `layout.games(root)` lists the games a checkout can be edited for: The Lost Age once its places are tables (`games/tla/src/field/map_resources.s`, alchemy after 2026-11-11). `server.py --game tla` opens The Lost Age; without it the server opens the game used last (`settings.json`). The page's game menu posts `/api/game`, which restarts the command-line server for the other game or, in the app (`desktop.py`), starts a new server and moves the window to it. Each game has its own Undo history. Setup's first build and Update build every game `layout.editions(root)` lists. Data that differs per game is in `gsmap/data/tla/` (walkability ranges, sprite preview frames), beside `flags_tla.json` (chest flags nothing in the source names).

What differs in The Lost Age, by file:

- **Places:** `map/resources.tsv` names each place's tile sheets (`map/resources.s` or `field/map_resources.s` before), as The Broken Seal's does. `contents.tsv` has seven blocks (`shape_grid` and `scene`, no `markers`). Heights are `shape_grid.tsv`, which a place can borrow apart from its grid (`grid.SHAPE_GRIDS`), and `grid_shape.tsv` holds each cell's attribute flags (0x20 ledge, 0x40 climbable, 0x80 jump), which the walk reads instead of behaviours 252 and 253. Height kinds 10, 11, 14 and 15 differ (`walk.py`).
- **Chests** are rows of `field/scene_items.s` (`scene_items Scene, flag`, then `item kind, point, flag, contents`), standing on the numbered points of the place's `points.tsv` (`gsmap/treasure.py`). Jars, barrels, ground items, Mimics and summon tablets are rows too; at most 16 per scene. A tablet's flag and contents are both its summon (`SUMMON_ZAGAN` on). A place that borrows another's points (`empty_map`'s) gets its own on its first chest edit.
- **Arrival points:** a scene's C rows first, then the place's own `entrances.tsv` (`gsmap/map_entrances.py`), as `Field_ApplyEntrance` does; most places have only the second.
- **Scenes:** `scenes.tsv` rows (`scenes.s` before) have six columns, the kind named from `enum SceneType`. The entry table has a seventh getter, `Scene_PrepareMap`, which the walk's room changes follow too. Overlays reuse generic table names (`gSceneExits` is in 108 files), so an overlay's C files come from its block in `system/overlay/overlay.ld`, the script's own macros expanded (since alchemy 7d77375c81 a block is `OVERLAY_SCENE(name, ...)` and links shared scene modules from lists such as `FIELD_EFFECT_TEXT`; those count as the overlay's C too). Event cells are 1 to 230.
- **World map:** 32×32 chunks, layer 1 at chunk + 1024, no alternates; a cell word's bits 24-29 are the region, 30 landing and 31 beach; each region picks one of four graphics sets (`region // 10`). Town icons are rows of `field/world_map_places.tsv` (`.s` before), row i raising step trigger 100 + i, and they are the pause-map markers too; moving one rewrites its row. A new icon is a row after the ship's (the last of the original's), so none renumbers; removing one moves the added rows after it up, their triggers with them. Rows under `.ifdef TLA_EDITION_JA` (one marker, one place's battle rules) are another edition's and are skipped (`layout.assembled`).
- **Battles:** two zones per place rule (ordinary ground and second-zone ground), ship rules, region % 20.
- **Mod:** the same hook line in `system/main_routine.c`; the mod links after `overlays.list.o(.rodata)` and adds its `.data`; `struct SceneEntries` with `placements` and `SceneRegion`. The ROM has about 538 KiB free.

Saved scene edits carry a fingerprint of the table they were made for. A table renamed upstream follows it. An edit to a table whose original contents changed is kept but left out of the game, and Check reports it.

### Tests

- `python3 tests/safety.py`: what must never go wrong: failures and crashes leave no half-saved files, undo and redo step through saved actions in order and a new change clears redo, chests stay in their own rooms, bad values and hostile patches are refused, renamed or changed tables are handled, an unknown layout is reported rather than guessed at.
- `python3 tests/placement.py`: the walking rules against the game: the people placed in eight towns are talkable and their ways out reachable, and in Imil the ice, an unreachable snowy spot (with its leveling fix), a narrow lane, a doorstep and a wall are each warned about.
- `python3 tests/features.py`: the newer features' edge cases on throwaway copies: removing added people, where Play starts, export names, world map step spots and town icons, encounter zones and what Reset restores, the atlas cache, Check's world map problems, the commit a mod starts from, which chest spots count toward the 10, and script descriptions in plain words.
- `python3 tests/edits.py`: saves block, walkability and height edits on a copy of real maps and checks they read back, with nothing else changed, and that heights made in the editor are added to `shapes.tsv` only when painted, reusing an identical row.
- `python3 tests/legacy_maps.py`: converting old-layout map files (`map.txt`, `cell_pictures.tsv`, `map.inc`) into the table files, as Update does, and merging chest rows.
- `python3 tests/i18n.py`: every message the code shows is translated in every language, and each translation keeps its `{placeholders}`, HTML tags and keys (⌘ ⇧ ⌥ ▶).
- `python3 tests/tla_scenes.py`: The Lost Age's scenes: every scene's tables, events, doors, arrival points, room cell changes and walk load; Daila, Madra, Lemuria and Magma Rock agree with their C (doors to the right arrival points, people's lines, people on scene points); a map's own `entrances.tsv` saves back byte for byte. Give it a copy (`--quick` skips the walks).
- `python3 tests/tla_chests.py` and `python3 tests/tla_world.py`: The Lost Age's chests (reading every scene's rows, adding, moving and removing on a copy, byte for byte back) summon tablets, and its world map, battles and walking (the world renders and round-trips, town icons are added and removed back to the same bytes, every place rule and region reads, a walk builds for every place).
- `python3 tests/roundtrip.py`: loads and re-saves every map grid, cell and shape table, chest list and the world map's blocks, in either layout (on 9bf56b6993, 1,235 files with the debug-room mod and 1,223 on a plain checkout; 721 on an old-layout checkout). All must come out byte-identical. This guarantees that saving a map only changes what you edited.

### Languages

The editor's own words are translated; the game stays English. Write each message in English, wrapped so it can be found: `tr("…")` in Python (`gsmap/i18n.py`), `T('…')` in the pages (`static/i18n.js`). The first argument is always one plain string; changing parts are `{name}` placeholders (`tr("Map {n} has {k} chests", n=n, k=k)`), and plurals are two whole templates. Text in the HTML pages, and whole texts or titles that scripts put in the page, are translated as they appear when they match a message exactly; anything inside a `data-notr` element (the game's names and dialogue) is left alone. Don't translate what's written into files (mod.c, en.po, the exported readme) or compared by code.

`python3 tools/extract_strings.py` collects every message into `static/i18n/<lang>.json` (English → translation), adding new ones empty and dropping ones the code no longer has; `--check` fails if any are out of step or untranslated. The language picked in the 🌐 menu is kept in the editor's settings (`language`); until one is picked, the browser's preferred languages decide. Each request's messages use it (`i18n.begin` in both servers), and the pages get their catalog from `/i18n-strings.js`. To add a language, add it to `LANGS` in `gsmap/i18n.py`, run the extractor, and fill in the new file.

The README and these docs are translated too: `README.<lang>.md` beside the README, and `docs/<lang>/` for `DEVELOPING.md`, `PRODUCT.md`, `SPEC.md` and `research/`. `docs/upstream-issues.md` (for alchemy's English tracker), `docs/releases/` and `THIRD_PARTY_NOTICES.md` stay English. The English files are the originals: change them first, then the translations, and run `python3 tools/doc_translations.py --stamp` to record which English text each translation now follows. Without `--stamp` it checks every translation's links, headings, web addresses and `code` spans, and lists any whose English has changed since. The walkability brushes' names and meanings, in `gsmap/data/collision.json`, are collected by the extractor too.

## Docs

- [`SPEC.md`](SPEC.md): the editor spec, invariants and staged build plan.
- [`research/`](research/): evidence with file:line references.
  - `rendering.md`: placeholders, tilesets, windows, blending, animation.
  - `local-connections.md`: scenes, exits, markers, NPCs, new maps.
  - `overworld.md`: the world map.
