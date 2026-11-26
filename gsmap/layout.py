"""Everything the editor knows about where alchemy keeps things and what it
calls them. When upstream reorganises, this file is where the fix goes, and
gsmap/preflight.py is what says so. Paths are relative to the checkout.
"""

import os

# The game the editor is working on: "tbs" (The Broken Seal) or "tla" (The
# Lost Age). select() rebinds every path below for it; modules read them as
# layout.NAME when they run, never copying them at import.
GAMES = ("tbs", "tla")
GAME = "tbs"


def _bind(game):
    GAME = game
    GAME_DIR = f"games/{game}"
    SRC = f"{GAME_DIR}/src"
    INCLUDE = f"{GAME_DIR}/include"

    # Maps and what they draw
    MAPS = f"{SRC}/map"                                # <place>/header.tsv, grid_*.tsv, cell_tiles.tsv, shapes.tsv, spots.tsv
                                                       # (map.inc, map.txt, cell_pictures.tsv before 2026-11-25; map_NNN/ before 2026-11-13)
    MAP_LIST = f"{SRC}/map/maps.tsv"                   # the places' folders in Game Pak order, and a label where the folder's isn't used
    MAP_HEADER = "header.tsv"                          # a place's header, beside layers.tsv, contents.tsv and spots.tsv
    MAP_FILES = ("map.inc", "map.s")                   # a place's header and markers before 2026-11-25 (map.s before 2026-11-17)
    MAP_TABLES = (f"{SRC}/map/resources.s", f"{SRC}/map/resources.c", f"{SRC}/map/maps.c")
                                                       # gMaps: each map's resources (resources.c before 2026-11-25, maps.c before 2026-11-17)
    TILESETS = f"{SRC}/graphics/tileset"               # <set>/packed.tsv: each part's packed file, its picture beside it (since 2026-11-25)
    DIRECTORY = f"{SRC}/gamepak/resource_directory.s"  # Resource_DirectoryTable
    DIRECTORY_LABEL = "Resource_DirectoryTable:"
    FIRST_MAP_ENTRIES = ("Field_EmptyMap", "Field_Map001")  # what gMaps' positions count from (Map001 before 2026-11-17)

    # Scenes
    SCENE_TABLE = f"{SRC}/field/scenes.s"              # gScenes
    # Since 2026-11-25 gScenes names its overlay (OverlayId_, a row of DIRECTORY),
    # area (enum AreaId) and map (MapIndex_, a `map` row of MAP_ROWS).
    AREA_IDS = f"{INCLUDE}/area_ids.h"
    MAP_ROWS = f"{SRC}/map/resources.s"
    SCENE_SOURCES = (f"{SRC}/scene", f"{SRC}/debug")   # where the overlays' C lives
    EXIT_NAMES = f"{INCLUDE}/scene_exits.h"
    EXIT_REQUEST = "Import_EventSetExitRequest"        # what a scene script calls to leave
    WORLD_PLACEMENTS = "gWorldMapActorPlacements"
    # Pause-map markers, actor 11 + row: gMapScreen_AreaMarkers in map_screen_markers.c since
    # 2026-11-25, gWorldPicture_AreaMarkers before (scripts.s before 2026-11-17).
    AREA_MARKERS = (f"{SRC}/field/map_screen_markers.c", f"{SRC}/field/world_picture_markers.c", f"{SRC}/field/scripts.s")
    AREA_MARKERS_LABELS = ("gMapScreen_AreaMarkers", "gWorldPicture_AreaMarkers")
    SCENE_HEADERS = {f"{INCLUDE}/field/scene.h": ["struct SceneEntryPoints) == 48", "struct SceneExitRegion) == 16"],
                     f"{INCLUDE}/field/scene_tables.h": ["struct SceneEntrance) == 24", "struct ActorPlacement) == 24",
                                                         "struct Trigger) == 12"]}

    # What a table's name says it holds (scene overlay symbols), for gsmap.scenes.
    TABLE_WORDS = (("entrances", "Entrances"), ("exits", "Exits"), ("placements", "Placements"),
                   ("events", "Triggers"), ("regions", "Regions"))

    # Text
    TEXT_EN = f"{GAME_DIR}/text/en.po"

    # Where the editor reads the game's names from: none of them ship with it.
    FLAG_NAMES = f"{INCLUDE}/flags.h"                  # FLAG_* defines
    SPRITE_NAMES = f"{INCLUDE}/sprite_ids.h"           # enum SpriteId
    ITEM_TABLE = f"{SRC}/game/item_table.c"            # type and icon per item
    ITEM_NAMES = f"{INCLUDE}/item_ids.h"               # enum ItemId: which row each [ITEM_*] is
    AREA_RULES = (f"{SRC}/field/area_name_rules.s", f"{SRC}/field/scene_rules.s")  # gArea_NameRules (scene_rules.s before 2026-11-25)
    SPRITE_TABLE = f"{SRC}/graphics/sprite/sprites.tsv"  # a row per sprite id; its pictures column names <name>.png
    SPRITE_PICTURE_DIR = f"{SRC}/graphics/sprite"
    SPRITE_PICTURE = f"{SRC}/graphics/sprite/spr_{{id:03d}}.png"  # before 2026-11-13, with no sprites.tsv

    # The world map
    WORLD_BLOCKS = f"{SRC}/map/world/blocks.tsv"
    # Newest first: cell_tiles.tsv and collision.tsv since 2026-11-25.
    WORLD_CELLS = (f"{SRC}/map/default/cell_tiles.tsv", f"{SRC}/map/default/cell_pictures.tsv")
    WORLD_COLLISION = (f"{SRC}/map/default/collision.tsv", f"{SRC}/map/default/collision.txt")
    WORLD_GRAPHICS = f"{SRC}/graphics/world_map"
    # The world's shape (gsmap.world): chunks of 16x16 cells per side, and
    # where layer 1's chunks start (chunk c's overlay is c + WORLD_LAYER1).
    WORLD_CHUNKS, WORLD_LAYER1 = 16, 320
    WORLD_REGION_MASK = 0x7F       # a cell word's bits 24 up: its terrain kind (encounter region)
    WORLD_STEP_LAST = 239          # step codes 1 to this lead somewhere
    WORLD_ENCOUNTER_REGIONS = None  # battles read the region as it is
    WORLD_PLACES = None            # town icons are gWorldMapActorPlacements rows
    # Graphics sets: (ground tiles, overlay tiles, palette, attributes table or
    # None for WORLD_COLLISION); a chunk is drawn in set B where it's snowy.
    WORLD_SETS = {"a": (("tiles_a", "tiles_b"), ("tiles_c", "tiles_d"), "palette_a", None),
                  "b": (("tiles_f", "tiles_g"), ("tiles_h", "tiles_i"), "palette_b", None)}
    WORLD_REGION_SETS = None       # TLA: region // 10 -> set

    # Art cut at runtime
    ITEM_ICON_LIST = f"{SRC}/graphics/ui/menu_icons/list.tsv"  # since 2026-11-25: a row per picture, `gItemIcons\t<name>` -> <name>.png beside it
    ITEM_ICONS = f"{SRC}/graphics/ui/menu_icons.s"     # before: gItemIcons, icon n is its n-th label's .incbin, as a .png
    ITEM_ICON = f"{SRC}/graphics/ui/menu_icons/item_{{icon:03d}}.png"  # before 2026-11-13

    # The mod's folder and hook
    MOD = f"{SRC}/mod"
    HOOK_FILE = f"{SRC}/system/main_routine.c"
    # The line Scene_LoadOverlay loads a scene's overlay with, and the mod's call
    # after it. Alchemy renamed gMainRoutineWork to gMainRoutineState after
    # 0240eeebad; older copies have the first spelling.
    HOOKS = (
        ("  Overlay_Load(table[gMainRoutineState.next].resourceId, &gOverlayArea);\n",
         "  MOD_SCENE_LOADED(gMainRoutineState.next, &gOverlayArea);\n"),
        ("  Overlay_Load(table[gMainRoutineWork.next].resourceId, &gOverlayArea);\n",
         "  MOD_SCENE_LOADED(gMainRoutineWork.next, &gOverlayArea);\n"),
    )
    # Where the mod's object joins the link: last in the Game Pak, after the
    # scene overlays' list (after the overlays themselves before 9bf56b6993).
    # Alchemy lists objects in its linker script; copies set up before 2026-11-12
    # list them in objects.tsv instead.
    _MOD_LINK = f'        "*/{MOD}/mod.o"(.text)\n        "*/{MOD}/mod.o"(.rodata)\n'
    OBJECT_LISTS = (
        (f"{GAME_DIR}/ld_script.ld", f'        "*/{SRC}/system/overlay/overlays.list.o"(.data .overlays)\n', _MOD_LINK),
        (f"{GAME_DIR}/ld_script.ld", f'        "*/{SRC}/system/overlay/overlays.o"(.data .overlays)\n', _MOD_LINK),
        (f"{GAME_DIR}/objects.tsv",
         f"main\trom_tail_02\t{SRC}/system/overlay/overlays\n",
         f"main\trom_tail_02\t{MOD}/mod\t.text\n"
         f"main\trom_tail_02\t{MOD}/mod\t.rodata\n"),
    )

    if game == "tla":
        # The Lost Age's gMaps rows are in field/map_resources.s, in the same
        # `map Name, Field_X, Tileset_P, A, B, C, D` form.
        MAP_TABLES = MAP_ROWS = f"{SRC}/field/map_resources.s"
        MAP_TABLES = (MAP_TABLES,)
        # The world map: 32x32 chunks, layer 1 at c + 1024, no alternates. A
        # cell word is block (0-15), step code (16-23), region (24-29), landing
        # (30), beach (31). The cells' tiles are default/cells.tsv (16 numbers
        # a row, 4 per block) and their walkability default/attributes.tsv
        # (bytes, 16 a row). gWorldMap_GraphicsResources (field/facing.c) picks
        # a set by region // 10: tiles 1-2 ground, 3-4 overlay, own attributes.
        WORLD_CELLS = (f"{SRC}/map/default/cells.tsv",)
        WORLD_COLLISION = (f"{SRC}/map/default/attributes.tsv",)
        WORLD_CHUNKS, WORLD_LAYER1 = 32, 1024
        WORLD_REGION_MASK = 0x3F
        WORLD_STEP_LAST = 230          # CELL_BEHAVIOR_EVENT_LAST
        WORLD_ENCOUNTER_REGIONS = 20   # battles read region % 20 (field_sequence_encounter.c)
        # gWorldMapPlaces: row i is the icon raising step trigger 100 + i, and the pause-map marker.
        WORLD_PLACES = f"{SRC}/field/world_map_places.s"
        WORLD_SETS = {s: ((f"tiles_{s}1", f"tiles_{s}2"), (f"tiles_{s}3", f"tiles_{s}4"), f"palette_{s}",
                          None if s == "a" else f"{SRC}/graphics/world_map/attr_{s}.tsv") for s in "abcd"}
        WORLD_REGION_SETS = {2: "b", 3: "d", 4: "c"}  # tropical, blizzard, snowfield (field_world_map.c)

    # Battles (gsmap.encounters)
    ENCOUNTER_ZONES = f"{SRC}/field/encounter_zones.c"
    ENCOUNTER_RULES = f"{SRC}/field/world_map_encounter_rules.c"
    # BATTLE_ENVIRONMENT_*, WORLD_MAP_ENCOUNTER_REGION_* (in module/field/field.h before 2026-11-17),
    # and since 2026-11-25 ENCOUNTER_ZONE_* (enum EncounterZoneId), which the rules name zones by.
    ENCOUNTER_RULE_NAMES = (f"{INCLUDE}/field/field.h", f"{INCLUDE}/module/field/field.h",
                            f"{INCLUDE}/field/field_sequence.h")
    SCENE_ENCOUNTER_RULES = f"{SRC}/field/encounter_rules.s"  # gScene_EncounterRules: places' zones
    FORMATIONS = f"{SRC}/battle/formations.c"
    ENEMY_IDS = f"{INCLUDE}/enemy_ids.h"
    SHIP_ENCOUNTER_RULES = None        # gWorldMap_ShipEncounterRules' array, where the game has one
    BATTLE_FORESTS = (2, 6)            # BATTLE_ENVIRONMENT_FOREST, _SNOW_FOREST
    # gScene_EncounterRules' last two numbers: TBS a shift (1: anywhere) and a
    # zone; TLA ordinary ground's zone and the second zone (MAP_CELL_SECOND_ZONE).
    SCENE_RULE_TWO_ZONES = False

    # Walking (gsmap.walk)
    TERRAIN_TABLES = f"{SRC}/field/terrain_tables.c"
    # Which sixteen height functions (field_terrain.c / field_tile_animation.c)
    # and where ledges, climbing spots and gaps are marked: TBS cell behaviors
    # 252, 253, 254; TLA the flags plane's 0x20, 0x40, 0x80 (MapCellAttribute).
    TERRAIN_HEIGHTS = game
    WALK_FLAGS = None

    if game == "tla":
        # The rules name their regions in an enum inside the rules file, the
        # environments in field/map_grid.h, a zone in the file or event_commands.h.
        ENCOUNTER_RULE_NAMES = (ENCOUNTER_RULES, f"{INCLUDE}/field/map_grid.h",
                                f"{INCLUDE}/field/event_commands.h", f"{INCLUDE}/flags.h")
        SHIP_ENCOUNTER_RULES = "gWorldMap_ShipEncounterRules"
        BATTLE_FORESTS = (2, 6, 12)    # and BATTLE_ENVIRONMENT_BLIZZARD_FOREST
        SCENE_RULE_TWO_ZONES = True
        WALK_FLAGS = {"ledge": 0x20, "climb": 0x40, "jump": 0x80}

    # Build output: the English edition.
    EDITION = f"{game}-en"
    ROM = f"out/{EDITION}/{EDITION}.gba"
    ELF = f"out/{EDITION}/{EDITION}.elf"
    globals().update({k: v for k, v in locals().items() if k != "game"})


def select(game):
    """Point every path at this game's folder."""
    if game not in GAMES:
        raise ValueError(f"unknown game {game!r}")
    _bind(game)


_bind("tbs")


def first_existing(root, paths):
    """The first of these paths this checkout has (the first when none is there)."""
    return next((p for p in paths if os.path.exists(os.path.join(root, p))), paths[0])


def first_map_entry(entries):
    """The directory label gMaps' positions count from, as this checkout names it."""
    return next((e for e in FIRST_MAP_ENTRIES if e in entries), FIRST_MAP_ENTRIES[0])


def map_table(root):
    return first_existing(root, MAP_TABLES)


def _read(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def object_list(root):
    """(path, the line the mod's rows follow, the rows) for this checkout: the
    first whose line its file has, then the first whose rows it has, else the
    first whose file exists."""
    texts = {path: _read(root, path) for path, _, _ in OBJECT_LISTS}
    for part in (1, 2):
        for entry in OBJECT_LISTS:
            text = texts[entry[0]]
            if text is not None and entry[part] in text:
                return entry
    return next((e for e in OBJECT_LISTS if texts[e[0]] is not None), OBJECT_LISTS[0])


def hook(root):
    """(the overlay-loading line, the mod's call) as this checkout spells them."""
    text = _read(root, HOOK_FILE) or ""
    return next((h for h in HOOKS if h[1] in text or h[0] in text), HOOKS[0])


MOD_INCLUDES = ("types.h", "field/scene.h", "field/scene_tables.h", "system/frame.h", "system/main_routine_state.h",
                "field/event_commands.h", "field/field_state.h", "field/field_sequence.h", "scene_ids.h",
                "scene_exits.h", "game/game.h", "window/window.h", "system/system.h", "field/field.h")
# Between 2026-11-17 and the State rename after 0240eeebad.
MOD_INCLUDES_WORK = ("types.h", "field/scene.h", "field/scene_tables.h", "system/frame.h", "system/main_routine_work.h",
                     "field/event_commands.h", "field/field_work.h", "scene_ids.h", "scene_exits.h", "game/game.h",
                     "window/window.h", "system/system.h", "field/field.h")
# Before 2026-11-17 the headers sat flat or under module/<bank>/.
MOD_INCLUDES_FLAT = ("types.h", "field/scene.h", "field/scene_tables.h", "frame.h", "main_routine_work.h",
                     "module/field/event_commands.h", "field_work.h", "scene_ids.h", "scene_exits.h",
                     "module/game/game.h", "module/window/window.h", "module/system/system.h", "system.h", "game.h",
                     "field.h", "window.h")


def state_names(root):
    """True when this checkout names the engine's state gMainRoutineState and
    gFieldState (after 0240eeebad), not gMainRoutineWork and gFieldWork."""
    return os.path.exists(os.path.join(root, INCLUDE, "system/main_routine_state.h"))


def mod_includes(root):
    """The headers mod.c includes, as this checkout lays them out."""
    if os.path.isdir(os.path.join(root, INCLUDE, "module")):
        return MOD_INCLUDES_FLAT
    return MOD_INCLUDES if state_names(root) else MOD_INCLUDES_WORK


# What mod.c calls the engine's state, by state_names(): the main routine's
# state, its reset to defaults, and the field's state.
ENGINE_NAMES = {True: {"MAIN": "gMainRoutineState", "INIT": "MainRoutineState_InitializeDefaults", "FIELD": "gFieldState"},
                False: {"MAIN": "gMainRoutineWork", "INIT": "MainRoutineWork_InitializeDefaults", "FIELD": "gFieldWork"}}


def engine_names(root):
    return ENGINE_NAMES[state_names(root)]

