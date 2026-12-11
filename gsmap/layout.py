"""Everything the editor knows about where alchemy keeps things and what it
calls them. When upstream reorganises, this file is where the fix goes, and
gsmap/preflight.py is what says so. Paths are relative to the checkout.
"""

import os
import re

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
    MAP_TABLES = (f"{SRC}/map/resources.tsv", f"{SRC}/map/resources.s", f"{SRC}/map/resources.c", f"{SRC}/map/maps.c")
                                                       # gMaps: each map's resources (resources.tsv since alchemy a5babf8672, the
                                                       # build writing resources.s from it; resources.c before 2026-11-25, maps.c
                                                       # before 2026-11-17)
    TILESETS = f"{SRC}/graphics/tileset"               # <set>/packed.tsv: each part's packed file, its picture beside it (since 2026-11-25)
    # syResourceDirectoryTable in system/ since alchemy d9f01a96fb; Resource_DirectoryTable in gamepak/ before.
    DIRECTORIES = (f"{SRC}/system/resource_directory.s", f"{SRC}/gamepak/resource_directory.s")
    DIRECTORY_LABELS = ("ResourceDirectoryTable:", "syResourceDirectoryTable:", "Resource_DirectoryTable:")
    FIRST_MAP_ENTRIES = ("Field_EmptyMap", "Field_Map001")  # what gMaps' positions count from (Map001 before 2026-11-17)

    # Scenes
    # gScenes: scenes.tsv since alchemy a5babf8672 (the build writes scenes.s from it).
    SCENE_TABLES = (f"{SRC}/field/scenes.tsv", f"{SRC}/field/scenes.s")
    SCENE_TABLE = SCENE_TABLES[0]                      # the newest spelling, for messages
    # Since 2026-11-25 gScenes names its overlay (OverlayId_, a row of DIRECTORY),
    # area (enum AreaId) and map (MapIndex_, a row of map_table()).
    AREA_IDS = f"{INCLUDE}/area_ids.h"
    SCENE_SOURCES = (f"{SRC}/scene", f"{SRC}/debug")   # where the overlays' C lives
    EXIT_NAMES = f"{INCLUDE}/scene_exits.h"
    EXIT_REQUEST = "Import_EventSetExitRequest"        # what a scene script calls to leave
    # and its names since alchemy d9f01a96fb (sy) and 278d894878 (sl, SGL's prefix)
    EXIT_REQUESTS = (EXIT_REQUEST, "syImportScriptSetExitRequest", "slImportScriptSetExitRequest")
    EXIT_REQUEST_HELPERS = ()                          # header inlines that only pass their argument on to it
    WORLD_PLACEMENTS = ("gWorldMapActorPlacements", "WorldMapActorPlacements")  # WorldMap... since d9f01a96fb
    # Pause-map markers, actor 11 + row: gMapScreen_AreaMarkers in map_screen_markers.c since
    # 2026-11-25, gWorldPicture_AreaMarkers before (scripts.s before 2026-11-17).
    AREA_MARKERS = (f"{SRC}/field/map_screen_markers.c", f"{SRC}/field/world_picture_markers.c", f"{SRC}/field/scripts.s")
    AREA_MARKERS_LABELS = ("gMapScreen_AreaMarkers", "gWorldPicture_AreaMarkers", "MapScreenAreaMarkers")
    # Each check is met by any one of its spellings (SGL's typedefs since d9f01a96fb).
    # A key of several paths is met by the first that exists (scene.h's
    # checks are in scene_tables.h since 3a55647bcc).
    SCENE_HEADERS = {(f"{INCLUDE}/field/scene.h", f"{INCLUDE}/field/scene_tables.h"): [("struct SceneEntryPoints) == 48", "(SCENE_ENTRY_POINTS) == 48"),
                                                  ("struct SceneExitRegion) == 16", "(SCENE_EXIT_REGION) == 16")],
                     f"{INCLUDE}/field/scene_tables.h": [("struct SceneEntrance) == 24", "(SCENE_ENTRANCE) == 24"),
                                                         ("struct ActorPlacement) == 24", "(ACTOR_PLACE) == 24"),
                                                         ("struct Trigger) == 12", "(CUE) == 12")]}

    # What a table's name says it holds (scene overlay symbols), for gsmap.scenes.
    # Trigger tables are ...Cues since d9f01a96fb.
    TABLE_WORDS = (("events", "Cues"), ("entrances", "Entrances"), ("exits", "Exits"), ("placements", "Placements"),
                   ("events", "Triggers"), ("regions", "Regions"))
    # Offsets of the getter pointers in the overlay's entry table (struct
    # SceneEntryPoints, field/scene.h). The editor's kinds keep their own names:
    # "placements" are the game's actor placements and "events" its triggers.
    GETTER_OFFSETS = {"initialize": 0x04, "entrances": 0x0C, "exits": 0x14, "placements": 0x1C, "events": 0x24,
                      "regions": 0x2C}
    # enum SceneType's header, when gScenes names the kind (The Broken Seal: since 3a55647bcc)
    SCENE_KINDS = f"{INCLUDE}/game/main_routine_state.h"
    OVERLAY_SCRIPT = None                              # which C each overlay is built from, when the table names can't say
    # Collision codes a scene's events can answer (doors, signs, chests), and the
    # ones a new door or spot may take: low codes, then 239 downward, since chests
    # take 100..239 for their markers from 100 upward.
    EVENT_CODES = range(1, 240)
    FREE_CODES = tuple(range(1, 100)) + tuple(range(239, 99, -1))
    # The calls a room's code changes its cells with (gsmap.scene_cells), by what
    # they copy: "attributes" (where the party can walk and the height), "whole"
    # (that and the picture). Arguments: source x, y, width, height, then the
    # destination x, y, in grid cells.
    CELL_COPIES = {"CopyMetatileAttributes": "attributes", "CopyMetatileAttributeRect": "attributes",  # since d9f01a96fb
                   "CopyMetatiles": "whole", "CopyMetatileTilesMetatilesRect": "whole",
                   "CopyCellAttributes": "attributes", "CopyCellAttributeRect": "attributes",
                   "CopyCells": "whole", "CopyCellPictureCellsRect": "whole", "CopyCellTilesCellsRect": "whole"}
    CELL_COPY_PREFIX = r"(?:MapGrid_|fdMapGrid)"       # those calls' names start so (some through a `Far` stand-in)
    CELL_COPY_ORDER = {}                               # calls whose arguments come in another order
    CELL_SETS = {}                                     # calls that set one cell's behavior: name -> (x, z, layer, value) argument positions
    CHARACTERS = 7                                     # the party's characters, named from MsgCharacterName
    MAP_ENTRANCES = MAP_POINTS = None                  # a map's own arrival points and scene points, where it has them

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
    ACTOR_ANIMATIONS = f"{INCLUDE}/field/sprite.h"   # enum ACTOR_ANIMATION: what a person's animation numbers are
    # New sprites past the table's end (The Lost Age, which has no empty rows):
    # the line of the game's one sprite lookup that stops at its last sprite id,
    # as written and with the mod's hook (gsmap.modgen.ensure_sprite_hook). None:
    # new sprites fill empty rows instead (The Broken Seal).
    SPRITE_HOOK = None
    SPRITE_ID_LIMIT = 4096                             # ACTOR_CREATE_SPRITE_MASK + 1: a person's sprite is 12 bits
    if game == "tla":
        # fdResourceGetMetadataRecordStub reads sprite id >= SPRITE_COUNT as sprite 0.
        SPRITE_HOOK = (f"{SRC}/field/field_decompress.c", "    if (id >= SPRITE_COUNT)\n",
                       "    if (id >= MOD_SPRITE_COUNT(SPRITE_COUNT))\n")

    # The world map
    WORLD_BLOCKS = f"{SRC}/map/world/blocks.tsv"
    # Newest first: cell_tiles.tsv and collision.tsv since 2026-11-25.
    # metatile_tiles.tsv since alchemy d9f01a96fb
    WORLD_CELLS = (f"{SRC}/map/default/metatile_tiles.tsv", f"{SRC}/map/default/cell_tiles.tsv",
                   f"{SRC}/map/default/cell_pictures.tsv")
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
    # gmLoadOverlay in game/main_routine.c since d9f01a96fb; Scene_LoadOverlay in system/ before.
    HOOK_FILES = (f"{SRC}/game/main_routine.c", f"{SRC}/system/main_routine.c")
    # The line Scene_LoadOverlay loads a scene's overlay with, and the mod's call
    # after it. Alchemy renamed gMainRoutineWork to gMainRoutineState after
    # 0240eeebad; older copies have the first spelling.
    HOOKS = (
        # slOverlayLoad since alchemy 278d894878 (the system library took SGL's prefix).
        ("    slOverlayLoad(table[MainRoutineStateWork.next].resourceId, &OverlayArea);\n",
         "    MOD_SCENE_LOADED(MainRoutineStateWork.next, &OverlayArea);\n"),
        ("    slOverlayLoad(table[MainRoutineStateWork.next].resourceId, OverlayArea);\n",
         "    MOD_SCENE_LOADED(MainRoutineStateWork.next, (void *)OverlayArea);\n"),
        ("    syOverlayLoad(table[MainRoutineStateWork.next].resourceId, &OverlayArea);\n",
         "    MOD_SCENE_LOADED(MainRoutineStateWork.next, &OverlayArea);\n"),
        # The Lost Age's OverlayArea is an array of words (system/globals.h).
        ("    syOverlayLoad(table[MainRoutineStateWork.next].resourceId, OverlayArea);\n",
         "    MOD_SCENE_LOADED(MainRoutineStateWork.next, (void *)OverlayArea);\n"),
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
        (f"{GAME_DIR}/ld_script.ld", f'        "*/{SRC}/system/overlay/overlays.list.o"(.rodata)\n', _MOD_LINK),  # since 3a55647bcc
        (f"{GAME_DIR}/ld_script.ld", f'        "*/{SRC}/system/overlay/overlays.list.o"(.data .overlays)\n', _MOD_LINK),
        (f"{GAME_DIR}/ld_script.ld", f'        "*/{SRC}/system/overlay/overlays.o"(.data .overlays)\n', _MOD_LINK),
        (f"{GAME_DIR}/objects.tsv",
         f"main\trom_tail_02\t{SRC}/system/overlay/overlays\n",
         f"main\trom_tail_02\t{MOD}/mod\t.text\n"
         f"main\trom_tail_02\t{MOD}/mod\t.rodata\n"),
    )

    if game == "tla":
        # The Lost Age's gMaps rows are in map/resources.s (field/map_resources.s
        # before 3a55647bcc), in the same `map Name, Field_X, Tileset_P, A, B, C, D` form.
        MAP_TABLES = (f"{SRC}/map/resources.tsv", f"{SRC}/map/resources.s", f"{SRC}/field/map_resources.s")
        # Scenes: gScenes rows name their kind (enum SceneType) and add
        # attributes; the entry table (struct SceneEntries, scene_tables.h) adds
        # Scene_PrepareMap; the tables have no static asserts to check, so the
        # formats are checked by their members.
        SCENE_KINDS = f"{INCLUDE}/system/main_routine_state.h"
        SCENE_KINDS_SGL = f"{INCLUDE}/game/main_routine_state.h"  # since d9f01a96fb
        GETTER_OFFSETS = {**GETTER_OFFSETS, "prepareMap": 0x34}
        SCENE_HEADERS = {f"{INCLUDE}/field/scene_tables.h": [
            ("struct SceneEntries {", "struct SCENE_ENTRY_TABLE\n{"), ("u32 prepareMapVeneer;", "prepareMapStub;"),
            ("struct SceneEntrance {", "struct SCENE_ENTRANCE\n{"), ("struct ActorPlacement {", "struct ACTOR_PLACE\n{"),
            ("struct Trigger {", "struct CUE\n{"), ("struct SceneRegion {", "struct SCENE_REGION\n{")]}
        # Most trigger tables are gSceneEvents; the generic names (gSceneExits is
        # in 108 files) say nothing of which overlay they're in: the overlay's
        # block in overlay.ld does (`#elif defined(OVERLAY_Daila)`, `SCENE(daila)`).
        TABLE_WORDS = TABLE_WORDS + (("events", "Events"),)
        OVERLAY_SCRIPT = f"{SRC}/system/overlay/overlay.ld"
        # Event cell behaviors are 1 to 230 (CELL_BEHAVIOR_EVENT_LAST, field/map_grid.h);
        # chests are rows of field/scene_items.s, not cell codes.
        EVENT_CODES = range(1, 231)
        FREE_CODES = tuple(range(1, 231))
        # Copies of pictures alone (CopyCellsTo, CopyCellsLayered, ...) count as
        # "picture": they change only what shows (field/field_map_grid.c).
        CELL_COPIES = {"MapGrid_CopyCellAttributes": "attributes", "Map_CopyCellAttributeRect": "attributes",
                       "MapGrid_CopyCells": "whole", "Map_CopyCellsRect": "whole", "Map_CopyRawCellsRect": "whole",
                       "MapGrid_CopyCellsLayered": "picture", "MapGrid_CopyCellTilesCellsRect": "picture",
                       "MapGrid_CopyCellsTo": "picture", "MapGrid_CopyCellTilesIndicesRect": "picture"}
        # These two take the destination before the size: their arguments in the order above.
        CELL_COPIES.update({  # SGL's names since d9f01a96fb
            "fdMapGridCopyMetatileAttributes": "attributes", "fdMapCopyMetatileAttributeRect": "attributes",
            "fdMapGridCopyMetatiles": "whole", "fdMapCopyMetatilesRect": "whole", "fdMapCopyRawMetatilesRect": "whole",
            "fdMapGridCopyMetatilesLayered": "picture", "fdMapGridCopyMetatileTilesMetatilesRect": "picture",
            "fdMapGridCopyMetatilesTo": "picture", "fdMapGridCopyMetatileTilesIndicesRect": "picture"})
        CELL_COPY_ORDER = {"MapGrid_CopyCellsTo": (0, 1, 4, 5, 2, 3), "MapGrid_CopyCellTilesIndicesRect": (0, 1, 4, 5, 2, 3),
                           "fdMapGridCopyMetatilesTo": (0, 1, 4, 5, 2, 3),
                           "fdMapGridCopyMetatileTilesIndicesRect": (0, 1, 4, 5, 2, 3)}
        CELL_COPY_PREFIX = ""
        # (x, z, layer, value) positions; x and z are 16.16 pixels on the layer
        # (event_commands_field_psynergy.c, field_tile_animation.c).
        CELL_SETS = {"MapGrid_SetCellBehavior": (0, 1, 2, 3), "FieldMapGrid_SetCellBehavior": (0, 1, 2, 3),
                     "MapGrid_SetCellBehaviorAt": (1, 2, 0, 3), "Field_SetCellBehaviorAt": (1, 2, 0, 3),
                     "fdMapGridSetMetatileBehavior": (0, 1, 2, 3), "syFieldMapGridSetMetatileBehavior": (0, 1, 2, 3),
                     "fdMapGridSetMetatileBehaviorAt": (1, 2, 0, 3), "fdSetMetatileBehaviorAt": (1, 2, 0, 3),
                     "scFieldMapGridSetMetatileBehavior": (0, 1, 2, 3)}  # since alchemy 3a55647bcc
        CHARACTERS = 8
        # field/event_inline.h: static inline FieldEvent_SetExitRequest(exit) calls Import_EventSetExitRequest(exit).
        EXIT_REQUEST_HELPERS = ("FieldEvent_SetExitRequest", "syFieldScriptSetExitRequest",
                                "scFieldScriptSetExitRequest")  # since alchemy 3a55647bcc
        # Arrival points a scene's C doesn't list come from its map's entrances.tsv
        # (Field_ApplyEntrance, field/field_sequence_run.c), beside the scene
        # block contents.tsv names; points.tsv beside it holds the scene points.
        MAP_ENTRANCES, MAP_POINTS = "entrances.tsv", "points.tsv"
        # The world map: 32x32 chunks, layer 1 at c + 1024, no alternates. A
        # cell word is block (0-15), step code (16-23), region (24-29), landing
        # (30), beach (31). The cells' tiles are default/cells.tsv (16 numbers
        # a row, 4 per block) and their walkability default/attributes.tsv
        # (bytes, 16 a row). gWorldMap_GraphicsResources (field/facing.c) picks
        # a set by region // 10: tiles 1-2 ground, 3-4 overlay, own attributes.
        WORLD_CELLS = (f"{SRC}/map/default/metatiles.tsv", f"{SRC}/map/default/cells.tsv")  # metatiles.tsv since d9f01a96fb
        WORLD_COLLISION = (f"{SRC}/map/default/attributes.tsv",)
        WORLD_CHUNKS, WORLD_LAYER1 = 32, 1024
        WORLD_REGION_MASK = 0x3F
        WORLD_STEP_LAST = 230          # CELL_BEHAVIOR_EVENT_LAST
        WORLD_ENCOUNTER_REGIONS = 20   # battles read region % 20 (field_sequence_encounter.c)
        # gWorldMapPlaces: row i is the icon raising step trigger 100 + i, and the pause-map marker.
        # world_map_places.tsv since alchemy a5babf8672: a row each, its edition column "ja" or "!ja"
        # for a row of only (or all but) the Japanese edition; `place` rows in world_map_places.s before.
        WORLD_PLACES = (f"{SRC}/field/world_map_places.tsv", f"{SRC}/field/world_map_places.s")
        WORLD_SETS = {s: ((f"tiles_{s}1", f"tiles_{s}2"), (f"tiles_{s}3", f"tiles_{s}4"), f"palette_{s}",
                          None if s == "a" else f"{SRC}/graphics/world_map/attr_{s}.tsv") for s in "abcd"}
        WORLD_REGION_SETS = {2: "b", 3: "d", 4: "c"}  # tropical, blizzard, snowfield (field_world_map.c)

    # Chests (gsmap.chests). The Broken Seal's are cell markers with events;
    # FREE_CHEST_FLAGS is the editor's list of opened flags nothing uses (gsmap/data).
    FREE_CHEST_FLAGS = "flags.json"
    SCENE_ITEMS = TREASURE_ENUMS = SUMMON_NAMES = None
    # The mod (gsmap.modgen): the overlay table's struct and the members the
    # editor's kinds of table are got through, the build's define for the
    # English edition, and the title screen's entrance at power-on.
    ENTRY_STRUCT = "SceneEntryPoints"
    ENTRY_FIELDS = {"entrances": "entrances", "exits": "exits", "placements": "actorPlacements",
                    "events": "triggers", "regions": "regions"}
    REGION_STRUCT = "SceneExitRegion"
    EDITION_DEFINE = "TBS_EDITION_EN"
    TITLE_POWER_ON = "TITLE_AFTER_RUN"
    MOD_INCLUDES_GAME = None  # mod_includes() works out The Broken Seal's by checkout

    if game == "tla":
        # gSceneItems: a scene's chests, Mimics, Psynergy Stones and hidden
        # finds, standing on the points of its map's points.tsv (gsmap.treasure).
        SCENE_ITEMS = f"{SRC}/field/scene_items.s"
        TREASURE_ENUMS = (f"{SRC}/field/field_sequence_internal.h", f"{INCLUDE}/field/scene_tables.h",
                          f"{INCLUDE}/game/game.h",
                          f"{SRC}/field/field_mode_internal.h", f"{INCLUDE}/field/field_mode_functions.h",  # since d9f01a96fb
                          f"{SRC}/field/field_engine_internal.h", f"{INCLUDE}/field/field_engine_functions.h")  # since 3a55647bcc
        SUMMON_NAMES = f"{INCLUDE}/game/game.h"  # enum SummonId: what a summon tablet teaches
        FREE_CHEST_FLAGS = "flags_tla.json"
        # Cell codes a chest can't stand on besides EVENT_CODES: the search
        # spots of jars, barrels, boxes and graves, and walls.
        SEARCH_CODES, WALL_CODE = range(242, 248), 255
        # Its compiler puts Play's volatile const word in .data: kept in the Game Pak too.
        _MOD_LINK = (f'        "*/{MOD}/mod.o"(.text)\n        "*/{MOD}/mod.o"(.rodata)\n'
                     f'        "*/{MOD}/mod.o"(.data)\n')
        OBJECT_LISTS = ((f"{GAME_DIR}/ld_script.ld",
                         f'        "*/{SRC}/system/overlay/overlays.list.o"(.rodata)\n', _MOD_LINK),)
        ENTRY_STRUCT = "SceneEntries"
        ENTRY_FIELDS = {"entrances": "entrances", "exits": "exits", "placements": "placements",
                        "events": "triggers", "regions": "regions"}
        REGION_STRUCT = "SceneRegion"
        EDITION_DEFINE = "TLA_EDITION_EN"
        TITLE_POWER_ON = "TITLE_START"
        MOD_INCLUDES_GAME = ("types.h", "field/scene_tables.h", "system/frame.h", "system/main_routine_state.h",
                             "field/field_state.h", "field/event.h", "scene_ids.h", "scene_exits.h", "game/game.h",
                             "system/system.h", "field/field.h")

    # Battles (gsmap.encounters)
    ENCOUNTER_ZONES = f"{SRC}/field/encounter_zones.c"
    ENCOUNTER_RULES = f"{SRC}/field/world_map_encounter_rules.c"
    # BATTLE_ENVIRONMENT_*, WORLD_MAP_ENCOUNTER_REGION_* (in module/field/field.h before 2026-11-17),
    # and since 2026-11-25 ENCOUNTER_ZONE_* (enum EncounterZoneId), which the rules name zones by.
    ENCOUNTER_RULE_NAMES = (f"{INCLUDE}/field/field.h", f"{INCLUDE}/module/field/field.h",
                            f"{INCLUDE}/field/field_sequence.h", f"{INCLUDE}/field/field_mode.h",  # zones: field_mode.h since d9f01a96fb
                            f"{INCLUDE}/field/field_engine.h")  # and field_engine.h since 3a55647bcc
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
                                f"{INCLUDE}/field/event_commands.h", f"{INCLUDE}/field/script_commands.h",
                                f"{INCLUDE}/flags.h")
        SHIP_ENCOUNTER_RULES = ("gWorldMap_ShipEncounterRules", "WorldMapShipEncounterRules")
        BATTLE_FORESTS = (2, 6, 12)    # and BATTLE_ENVIRONMENT_BLIZZARD_FOREST
        SCENE_RULE_TWO_ZONES = True
        WALK_FLAGS = {"ledge": 0x20, "climb": 0x40, "jump": 0x80}

    # Build output: the English edition.
    EDITION = f"{game}-en"
    ROM = f"out/{EDITION}/{EDITION}.gba"
    ELF = f"out/{EDITION}/{EDITION}.elf"
    globals().update({k: v for k, v in locals().items() if k != "game"})


def games(root):
    """The games this checkout's source can be edited for: The Lost Age only
    once its places are tables (alchemy after 2026-11-11). Its map list is
    resources.tsv since alchemy a5babf8672; the resources.s beside it is
    then made by the build, so a fresh copy hasn't got it."""
    return [g for g in GAMES if g == "tbs" or any(
        os.path.exists(os.path.join(root, f"games/{g}/src/{rel}"))
        for rel in ("map/resources.tsv", "map/resources.s", "field/map_resources.s"))]


def editions(root):
    """What a build makes: every editable game's English edition."""
    return [f"{g}-en" for g in games(root)]


def select(game):
    """Point every path at this game's folder."""
    if game not in GAMES:
        raise ValueError(f"unknown game {game!r}")
    _bind(game)


_bind("tbs")


_COND = re.compile(r"^\s*\.(ifdef|ifndef|else|endif)\b[ \t]*(\w*)", re.M)


def assembled(text, at, start=0):
    """Whether the assembly line at `at` is assembled in the English edition:
    the .ifdef/.ifndef/.else/.endif on edition names (TLA_EDITION_JA..) from
    `start` to it, as world_map_places.s and encounter_rules.s keep another
    edition's rows."""
    stack = []
    for m in _COND.finditer(text, start, at):
        op, name = m.group(1), m.group(2)
        if op in ("ifdef", "ifndef"):
            on = name == EDITION_DEFINE
            stack.append(on if op == "ifdef" else not on)
        elif op == "else" and stack:
            stack[-1] = not stack[-1]
        elif op == "endif" and stack:
            stack.pop()
    return all(stack)


def _memory_bytes():
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        pass
    try:
        import subprocess
        return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout)
    except (OSError, ValueError):
        return 0


def build_jobs():
    """How many compile jobs a build may run at once: one per 4 GB of memory,
    no more than the processors, at least one. An 8 GB computer gets two;
    more froze one while building the compilers."""
    gb = _memory_bytes() // (1 << 30)
    return max(1, min(os.cpu_count() or 1, gb // 4 if gb else 2))


def first_existing(root, paths):
    """The first of these paths this checkout has (the first when none is there)."""
    return next((p for p in paths if os.path.exists(os.path.join(root, p))), paths[0])


def directory(root):
    """The resource directory's file, as this checkout places it."""
    return first_existing(root, DIRECTORIES)


def directory_label(text):
    """The directory table's label line, as this file spells it."""
    # At a line's start: the newest label is the end of the one before it
    # (syResourceDirectoryTable:).
    return next((l for l in DIRECTORY_LABELS if re.search(rf"^{re.escape(l)}", text, re.M)), DIRECTORY_LABELS[0])


def hook_file(root):
    """The file whose overlay-loading line the mod hooks."""
    return first_existing(root, HOOK_FILES)


def first_map_entry(entries):
    """The directory label gMaps' positions count from, as this checkout names it."""
    return next((e for e in FIRST_MAP_ENTRIES if e in entries), FIRST_MAP_ENTRIES[0])


def map_table(root):
    return first_existing(root, MAP_TABLES)


def scene_table(root):
    return first_existing(root, SCENE_TABLES)


def places_table(root):
    """The Lost Age's world map places table as this checkout keeps it."""
    return first_existing(root, WORLD_PLACES)


def in_edition(tag):
    """Whether a table row with this edition column is in the edition the editor
    works on: empty for every edition, "ja" for that one only, "!ja" for all
    but it (alchemy's ags-list)."""
    tag = (tag or "").strip().lower()
    if not tag:
        return True
    lang = EDITION_DEFINE.rsplit("_", 1)[-1].lower()
    return lang != tag[1:] if tag.startswith("!") else lang == tag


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
    text = _read(root, hook_file(root)) or ""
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


# Since d9f01a96fb: what declares the engine's state, the window colour, the
# scene script calls, the frame count and the entry table.
# A tuple is the first of its headers this checkout has (none: left out):
# 3a55647bcc folds field/scene.h into scene_tables.h and renames field_mode
# headers field_engine.
MOD_INCLUDES_SGL = {
    "tbs": ("types.h", ("field/scene.h",), "field/scene_tables.h", "system/globals.h", "game/main_routine_state.h",
            "field/field_state.h", ("field/field_engine_functions.h", "field/field_mode.h"), "field/script.h",
            "scene_ids.h", "scene_exits.h", "game/game.h", "window/window.h"),
    "tla": ("types.h", "field/scene_tables.h", "system/globals.h", "field/field_state.h",
            ("field/field_engine_functions.h", "field/field_mode_functions.h"), "scene_ids.h", "scene_exits.h",
            "game/game_functions.h", "window/window.h"),
}


def mod_includes(root):
    """The headers mod.c includes, as this checkout lays them out."""
    if sgl(root):
        here = lambda h: os.path.exists(os.path.join(root, INCLUDE, h))  # noqa: E731
        return tuple(h if isinstance(h, str) else next(x for x in h if here(x))
                     for h in MOD_INCLUDES_SGL[GAME] if isinstance(h, str) or any(here(x) for x in h))
    if MOD_INCLUDES_GAME:
        return MOD_INCLUDES_GAME
    if os.path.isdir(os.path.join(root, INCLUDE, "module")):
        return MOD_INCLUDES_FLAT
    return MOD_INCLUDES if state_names(root) else MOD_INCLUDES_WORK


# What mod.c calls the engine's state, by state_names(): the main routine's
# state, its reset to defaults, and the field's state.
ENGINE_NAMES = {True: {"MAIN": "gMainRoutineState", "INIT": "MainRoutineState_InitializeDefaults", "FIELD": "gFieldState"},
                False: {"MAIN": "gMainRoutineWork", "INIT": "MainRoutineWork_InitializeDefaults", "FIELD": "gFieldWork"}}


# Since alchemy d9f01a96fb (SGL's names): bare globals, SGL's prefixes.
ENGINE_NAMES_SGL = {"MAIN": "MainRoutineStateWork", "INIT": "gmMainRoutineStateInitDefaults", "FIELD": "FieldStateWork"}


def sgl(root):
    """Whether this checkout writes the engine in Sega SGL's names (alchemy
    d9f01a96fb and later): the main routine in game/, SCENE_ENTRY_POINTS, cues."""
    return os.path.exists(os.path.join(root, GAME_DIR, "src/game/main_routine.c"))


def engine_names(root):
    return ENGINE_NAMES_SGL if sgl(root) else ENGINE_NAMES[state_names(root)]

