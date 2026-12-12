"""gs-mapedit: a local map viewer for alchemy's Golden Sun: The Broken Seal.

    python3 server.py [--root ~/gs_project/alchemy-port] [--port 8765]

then open http://127.0.0.1:8765/
"""

import argparse
import base64
import contextlib
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import signal
import sys
import subprocess
import threading
import traceback
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from gsmap import fsio, host, i18n, layout, map_entrances, playtest, preflight, update
from gsmap.i18n import N_, tr
from gsmap.reset import reset_map, reset_world
from gsmap.doors import script_exit_kinds as script_kinds
from gsmap.messages import Messages
from gsmap.modgen import DamagedFile, Overrides, generate, sprite_rows, validate_rows
from gsmap.names import Names, read_flag_names
from gsmap.names import _read_sprites as read_sprites
from gsmap.project import Project
from gsmap.scenes import Scenes
from gsmap.scene_cells import room_changes
from gsmap.sceneedit import scene_tables
from gsmap.chests import ChestEditor
from gsmap.doors import DoorEditor
from gsmap import reshape as reshapemod
from gsmap.events import AT_SCENE_POINT
from gsmap.checks import Checker
from gsmap.encounters import Encounters
from gsmap import atlas as atlasmod
from gsmap import sprites as spritesmod
from gsmap import images as imagesmod
from gsmap import palettes as palettesmod
from gsmap import tileanim as tileanimmod
from gsmap import cycles as cyclesmod
from gsmap.events import EventEditor, flag_label, search_targets
from gsmap.connections import Connections
from gsmap import world as worldmod
from gsmap import patch as patchmod
from gsmap import modshare
from gsmap import setup as setupmod
from gsmap import tileset as tilesetmod
from gsmap.walk import Walk, flat_shapes

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")


# Terrain kinds (encounter regions) as overlay tints.
KIND_COLOURS = {1: (255, 214, 10, 90), 2: (255, 120, 40, 90), 3: (80, 200, 255, 90), 4: (190, 90, 255, 90),
                5: (60, 230, 120, 90), 6: (255, 80, 160, 90), 21: (240, 240, 255, 110), 31: (255, 50, 50, 90)}


EXPORTS = setupmod.EXPORTS
PATCHED = os.path.join(host.SHARED, "Patched")


def event_label(action):
    """What an Events panel action is called in Undo and Redo, kept in English and translated when shown."""
    labels = {"text": N_("changing some words"), "when": N_("changing when something happens"),
              "talk": N_("a new line"), "spot": N_("adding a sign or step message"),
              "remove": N_("removing an event"), "person": N_("adding a person"),
              "remove-person": N_("removing a person"),
              "region": N_("changing an exit area")}
    return labels.get(action, N_("an event change"))


def shown(entry):
    """A history entry with its label in the current language (labels are kept in English)."""
    return dict(entry, label=i18n.translate(entry["label"])) if entry else entry


class Cache:
    """Computed images by key. A slow image holds up only requests for itself,
    and one that a save outdated while it was being made isn't kept. `limits`
    caps how many of a kind (a key's first part) are kept, the newest."""

    def __init__(self, limits=None):
        self.lock = threading.Lock()
        self.items = {}
        self.making = {}
        self.drops = 0
        self.limits = limits or {}

    def get(self, key, make):
        with self.lock:
            if key in self.items:
                return self.items[key]
            one = self.making.setdefault(key, threading.Lock())
        with one:
            with self.lock:
                if key in self.items:
                    return self.items[key]
                drops = self.drops
            value = make()
            with self.lock:
                if self.drops == drops:
                    self.items[key] = value
                    limit = self.limits.get(key[0])
                    if limit is not None:
                        kept = [k for k in self.items if k[0] == key[0]]  # oldest first
                        for k in kept[:-limit]:
                            del self.items[k]
                self.making.pop(key, None)
            return value

    def drop(self, pred):
        with self.lock:
            self.drops += 1
            for k in [k for k in self.items if pred(k)]:
                del self.items[k]


MAX_REQUEST = 256 * 1024 * 1024  # room for a ROM and a patch, base64-encoded
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
# Pages run only the scripts shipped beside them, and talk only to this server. Text
# from files and patches also goes through esc(); this is the second line of defence.
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def host_allowed(headers, local_only=True):
    """A website can point its own name at 127.0.0.1 (DNS rebinding); the Host
    header it must then send gives it away."""
    if not local_only:
        return True
    return headers.get("Host", "").rsplit(":", 1)[0] in LOCAL_HOSTS


def game_script(root):
    """The page's view of which game is open and which it can switch to
    (prepended to the strings script)."""
    return (f"const GAME = {json.dumps(layout.GAME)}, EDITION = {json.dumps(layout.EDITION)}, "
            f"GAMES = {json.dumps(layout.games(root))};\n")


def make_handler(project, token=None, local_only=True, switch_game=None):
    """switch_game(game): open the other game; returns where the page goes next
    (the app starts a new server; the command line restarts this one)."""
    # The app runs one server per game in one process, layout being global:
    # once another game is open, this server answers nothing more.
    my_game = layout.GAME
    # A walking graph is several MB (walk.py): keep the places last walked.
    cache = Cache(limits={"walk": 8})
    state = {"scenes": None}
    names = Names(project.root)

    def scenes():
        if state["scenes"] is None:
            state["scenes"] = Scenes(project.root)
        return state["scenes"]

    fsio.recover(project.root)  # an action the editor died during

    # Each game keeps its own Undo history (The Broken Seal's under the name it always had).
    history_key = os.path.abspath(project.root) + ("" if layout.GAME == "tbs" else f":{layout.GAME}")
    history = os.path.join(setupmod.SUPPORT, "history", hashlib.sha1(history_key.encode()).hexdigest()[:12])

    def forget_loaded():
        """Files went back to an earlier state: drop what was read from them."""
        project.reload()
        state["world"] = None
        state["conn"] = None
        cache.drop(lambda k: True)

    def forget_update():
        """The update changed files (moved them, or moved them and put them
        back): what was read while it ran may be from either version."""
        with write_lock:
            forget_loaded()
            state["scenes"] = None

    def warm_thumbs():
        """Draw the atlas thumbnails not yet on disk, one at a time in the
        background, so the atlas fills in quickly (and instantly next time)."""
        if state.get("warming"):
            return
        state["warming"] = True

        def work():
            try:
                for n in atlasmod.missing_thumbs(project, setupmod.CACHE):
                    try:
                        cache.get(("thumb", n, atlasmod.thumb_path(project, setupmod.CACHE, n)),
                                  lambda n=n: atlasmod.thumb(project, setupmod.CACHE, n))
                    except Exception:  # noqa: BLE001  a place that can't be drawn shows blank
                        pass
            finally:
                state["warming"] = False
        threading.Thread(target=work, daemon=True).start()

    def sharing(n):
        """Maps drawn from any of map n's grid, heights or blocks: a save to
        one of those files changes what they show too."""
        here = project.maps[n]
        files = {here.grid_path(), here.source("SHAPES", "shapes.tsv"),
                 here.cells_path()}
        return {o.number for o in project.maps.values()
                if {o.grid_path(), o.source("SHAPES", "shapes.tsv"),
                    o.cells_path()} & files}

    def drop_scene_change(n):
        """After a chest, door or event save: what map n's files gave, and
        every walking graph, since an overlay's tables (which events, doors and
        arrival points say) serve the other maps of its scenes too."""
        same = sharing(n)
        cache.drop(lambda k: k[0] == "walk" or (k[1] in same and k[0] != "atlas"))  # tiles are unchanged

    def scene_by_id(sid):
        """Scene sid's row of gScenes, or None."""
        return next((s for s in scenes().scenes if s["id"] == sid), None)

    def room_cell_changes(sid):
        """The cell copies scene sid's own code makes (scene_cells.py); none
        when its overlay or sources can't be read, as before they were followed."""
        sc = scene_by_id(sid)
        if sc is None:
            return ()
        try:
            return room_changes(project.tbs, scenes().overlay(sc["overlay"]), sc["name"])
        except (OSError, ValueError):
            return ()

    def walk_for(n, sid, table=None, edits=(), shapes=()):
        """The walking graph of map n for scene sid, kept until a save changes
        anything (or built afresh around unsaved edits)."""
        def make():
            info = project.maps[n]
            events = EventEditor(project, scenes(), names).describe(info, sid, table)["events"]
            return Walk(project, info, events, DoorEditor(project, scenes(), names).entrances(sid), edits, shapes,
                        room_cell_changes(sid))
        if edits:
            return make()
        return cache.get(("walk", n, sid, table, i18n.current()), make)  # its words are in one language

    @contextlib.contextmanager
    def writing(label=None, where=None):
        """One user action: serialised, all its files land or none do, and it
        can be undone (and then redone) afterwards. `where` is the map number,
        or "world", so undo can show the place it changes."""
        undone = []
        with write_lock:
            try:
                with fsio.transaction(project.root, history, label or N_("your last change"), where) as txn:
                    try:
                        yield txn
                    except BaseException:
                        undone.append(txn)
                        raise
                    if txn.aborted:
                        undone.append(txn)
            finally:
                if undone:
                    # Its files are back as they were (the transaction has ended):
                    # what was read from them meanwhile, here or by a request
                    # running beside it, is wrong now.
                    project._sheet_cache.clear()
                    state["world"] = None
                    if undone[0].kept:
                        cache.drop(lambda k: True)
                state["conn"] = None  # an index a request rebuilt while this wrote may be stale

    def warm_up():
        """Do the slow first-time reads now, so the first click needn't wait."""
        try:
            sc = scenes()
            for s in sc.scenes:
                try:
                    o = sc.overlay(s["overlay"])
                except FileNotFoundError:
                    continue
                script_kinds(project.tbs, o)
        except Exception:
            pass  # the same read happens, and reports itself, when it's needed

    threading.Thread(target=warm_up, daemon=True).start()

    def scene_summary():
        rm = project.row_to_map()
        return [dict(s, map=rm.get(s["layered_row"])) for s in scenes().scenes]

    def entrance_numbers(ovl_id):
        try:
            o = scenes().overlay(ovl_id)
        except FileNotFoundError:
            return []
        nums = set()
        for name, t in o.tables.items():
            if t["kind"] == "entrances" and t["editable"]:
                nums |= {r["entrance"] for r in o.rows(name) if r["entrance"] >= 0}
        if layout.MAP_ENTRANCES:  # and the arrival points its scenes' maps keep (The Lost Age)
            de = DoorEditor(project, scenes(), names)
            for sc in scenes().scenes:
                if sc["overlay"] == ovl_id:
                    info = de.scene_map(sc["id"])
                    nums |= {e["entrance"] for e in map_entrances.read_entrances(info)} if info else set()
        return sorted(nums)

    def world():
        if state.get("world") is None:
            state["world"] = worldmod.World(project.root)
        return state["world"]

    def map_scenes(n):
        info = project.maps[n]
        points = map_entrances.read_points(info) if layout.MAP_POINTS else {}

        def scene_point_people(rows, shared):
            # People standing on a scene point (The Lost Age): x is the point's
            # number. The page draws them at the point; dragging one makes it
            # an ordinary placement at the drop point, unless the overlay also
            # serves another map (`shared`), where the same number is elsewhere.
            out = []
            for r in rows:
                if r.get("flags", 0) & AT_SCENE_POINT:
                    at = points.get(r["x"])
                    r = {**r, "point": r["x"], "px": at[0] if at else 0, "pz": at[1] if at else 0,
                         "point_shared": shared or at is None}
                out.append(r)
            return out

        rows = info.gmaps_rows()
        map_rows = set(rows)

        def table_elsewhere(o, sc, name, kind):
            # Whether a scene of another map gets this table from the same
            # overlay (its getter says so, or can't be read).
            for other in scenes().scenes:
                if other["overlay"] != sc["overlay"] or other["layered_row"] in map_rows:
                    continue
                try:
                    if name in scene_tables(project.tbs, o, kind, other["name"]):
                        return True
                except ValueError:
                    return True
            return False
        ov = Overrides(project.root)
        out = []
        for sc in scenes().for_rows(rows):
            o = scenes().overlay(sc["overlay"])
            # One overlay can serve several rooms (Fuchin Falls Cave's six):
            # only the tables this room's getters return; every one when that
            # can't be told.
            only = {}
            for k in {t["kind"] for t in o.tables.values()} & o.getters.keys():
                try:
                    only[k] = scene_tables(project.tbs, o, k, sc["name"])
                except ValueError:  # a getter's source it can't read
                    only[k] = None
            tables = []
            for name, t in sorted(o.tables.items(), key=lambda kv: (kv[1]["kind"], kv[0])):
                if not t["editable"]:
                    continue  # named like a table, but its bytes aren't one
                if only.get(t["kind"]) is not None and name not in only[t["kind"]]:
                    continue  # another room's
                over = ov.get(o.id, name)
                rows = over["rows"] if over else o.rows(name)
                if t["kind"] == "placements" and layout.MAP_POINTS:
                    rows = scene_point_people(rows, table_elsewhere(o, sc, name, t["kind"]))
                tables.append({
                    "symbol": name, "kind": t["kind"], "editable": t["editable"],
                    "overridden": over is not None,
                    "rows": rows,
                })
            if map_entrances.entrances_path(info):
                # The map's own arrival points, those the scene's C doesn't list.
                hidden = DoorEditor(project, scenes(), names).c_entrance_numbers(sc["id"])
                # Read-only where the map borrows another's (empty_map's): moving one would move them all.
                own = map_entrances.scene_folder(info) == info.folder
                tables.append({"symbol": map_entrances.SYMBOL, "kind": "entrances", "editable": own,
                               "overridden": False, "map_table": True,
                               "rows": map_entrances.as_table_rows(map_entrances.read_entrances(info), hidden)})
            out.append(dict(sc, getters={k: o.getter_name(k) for k in o.getters}, tables=tables))
        return out
    write_lock = threading.Lock()
    job_lock = threading.Lock()

    def claim_job():
        """A new export or patch job, made the running one; None if one already runs."""
        with job_lock:
            job = state.get("export")
            if job and not job["done"]:
                return None
            job = state["export"] = {"done": False, "ok": None, "log": [], "result": None, "error": None}
            return job
    # Bundled toolchain first (the app), then Homebrew; see gsmap/setup.py.
    build_env = setupmod.build_env()

    def make(target):
        p = subprocess.Popen(["make", f"-j{layout.build_jobs()}", target], cwd=project.root, env=build_env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                             start_new_session=True)
        setupmod.RUNNING.add(p)
        try:
            out, _ = p.communicate(timeout=1800)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            out = p.communicate()[0] + "\n" + tr("The build took too long and was stopped.")
        finally:
            setupmod.RUNNING.discard(p)
        return p.returncode, out.strip().split("\n")

    def refresh_mod(playable=None):
        """mod.c names addresses in the built scene code: bring it up to date
        with what was just built. playable switches Play's start-at-a-place code
        on or off. True if that changed mod.c."""
        path = os.path.join(project.root, layout.MOD, "mod.c")
        before = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        ov = Overrides(project.root)
        if playable is not None and bool(ov.data.get("playable")) != playable:
            ov.data["playable"] = playable
            ov.save()
        generate(project.root, scenes(), ov)
        return open(path, encoding="utf-8").read() != before

    def run_build(target, playable=None):
        if playable is not None:
            refresh_mod(playable)
        code, out = make(target)
        if code == 0 and refresh_mod():
            code, out = make(target)
        result = {"target": target, "exit": code, "tail": out[-40:]}
        if code != 0 and any("ags-text" in line or "message" in line.lower() or "edition" in line for line in out):
            bad = Messages(project.root).bad_lines()
            if bad:
                said = " ".join(bad[0][1].replace("{page_break}", " ").replace("{end_wait}", "").split())[:120]
                result["why"] = tr("A line you wrote can't be built: “{said}”. {why} "
                                   "Change its words in the Events panel, or use Undo. Your files are safe.",
                                   said=said, why=bad[0][2])
        if code != 0 and "why" not in result and any("location counter backwards" in line for line in out) \
                and sprite_rows(project.root):
            # The Lost Age's sprite bank ends where the next starts: new sprites past its room stop the link.
            result["why"] = tr("Your new sprites don't fit in the game's room for sprites. Give one fewer pictures, "
                               "or use Undo to take the last one back. Your files are safe.")
        return result

    def map_json(n):
        info = project.maps[n]
        planes = {}
        for plane in ("metatile", "collision", "shape"):
            try:
                g = project.load_grid(info, plane)
                planes[plane] = g.cells
            except FileNotFoundError:
                planes[plane] = None
        w, h = info.size
        family = tilesetmod.block_family(project, info)
        marker_path, marker_table = project.load_markers(info) if project.has_markers(info) else (None, None)
        grid_path = info.grid_path()
        out = {
            "number": n,
            "folder": os.path.relpath(info.folder, project.root),
            "tileset": info.tileset,
            "palette": info.palette,
            "resources": info.resources,
            "alternates": info.alternates,
            "size": [w, h],
            "bounds": info.bounds,
            "layers": [
                {
                    "index": i,
                    "origin": list(project.layer_origin(info, i)),
                    "priority": info.priority[i],
                    "char_base": info.char_base[i],
                    "raw": info.layers[i],
                }
                for i in range(len(info.layers))
            ],
            "metatile_count": len(project.load_metatiles(info).rows),
            # Stamps paste between maps of one block family (the same table,
            # or one copied from it and extended); retired blocks never.
            "metatiles_hash": hashlib.sha1(
                open(info.cells_path(), "rb").read()
            ).hexdigest()[:16],
            "shares_grid": sorted(o.number for o in project.maps.values()
                                  if o is not info and o.grid_path() == grid_path),
            "family": family[0],
            "family_size": family[1],
            "retired": sorted(tilesetmod.retired_blocks(project, info)),
            "own_tileset": tilesetmod.own_tileset(project, info),
            "markers": [
                {"index": i, "x": r[0], "z": r[1], "id": r[2]}
                for i, r in enumerate(marker_table.rows if marker_table else [])
                if tuple(r[:3]) != (0xFF, 0xFF, 0xFF)
            ],
            "markers_editable": bool(marker_path) and len(project.marker_users(marker_path)) == 1,
            # The Lost Age's chests stand on scene points: moving one rewrites no cell.
            "marker_cells": project.has_markers(info),
            "grids": planes,
            # layers the game shows faintly, as light glows (see Project.blend)
            "blend": project.blend(info),
            # heights for drawing ground-level things where the game shows them
            "shapes": project.shape_rows(info) if os.path.exists(info.source("SHAPES", "shapes.tsv")) else [],
            # 0xfff cells numbered as the game numbers them at load
            "blocks": project.resolved_blocks(info) if planes["metatile"] else None,
        }
        try:  # squares the Walkability tool leaves alone: their value is an event's code
            out["event_codes"] = DoorEditor(project, scenes(), names).event_codes(info)
        except (OSError, ValueError, KeyError):
            out["event_codes"] = []
        if not project.has_markers(info) and layout.GAME == "tla":
            # Its treasure, one marker per scene point a row stands on (gsmap.treasure).
            te = ChestEditor(project, None, names).treasure()
            out["markers"], out["markers_editable"] = te.markers(info), te.editable(info)
        return out

    def png(img):
        buf = io.BytesIO()
        img.save(buf, "PNG", compress_level=1)  # served locally: speed over size
        return buf.getvalue()

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=STATIC, **kw)

        def log_message(self, fmt, *args):
            pass

        def end_headers(self):
            # The pages too, so an updated editor isn't hidden by a cached copy.
            if not self.path.startswith("/api/"):
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            super().end_headers()

        def send_bytes(self, body, ctype, status=200):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj, status=200):
            self.send_bytes(json.dumps(obj).encode(), "application/json", status)

        def authorized(self):
            """With a token set, accept ?token=… (then a cookie) or the cookie."""
            if not token:
                return True
            query = parse_qs(urlsplit(self.path).query)
            if hmac.compare_digest(query.get("token", [""])[0], token):
                return "query"
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
            c = cookies.get("gsmap_token")
            return c is not None and hmac.compare_digest(c.value, token)

        def do_GET(self):
            if not host_allowed(self.headers, local_only):
                return self.send_json({"error": "forbidden"}, 403)
            i18n.begin(self.headers)
            path = self.path.split("?")[0]
            framed = re.match(r"/api/map/(\w+)", path)
            if framed and framed.group(1) in project.maps and project.refresh(project.maps[framed.group(1)]):
                cache.drop(lambda k: True)  # resized, or a resize undone: pictures of it are another size now
            auth = self.authorized()
            if not auth:
                return self.send_bytes(
                    (tr("Forbidden: open the URL with ?token=... printed by the server.") + "\n").encode(),
                    "text/plain; charset=utf-8", 403,
                )
            if layout.GAME != my_game and path.startswith("/api/"):
                return self.send_json({"error": tr("The editor switched to the other game. Reload this page.")}, 409)
            if auth == "query":
                # Remember the token in a cookie, then drop it from the address bar.
                self.send_response(303)
                self.send_header("Set-Cookie", f"gsmap_token={token}; Path=/; HttpOnly; SameSite=Strict")
                self.send_header("Location", path)
                self.end_headers()
                return
            try:
                if path == "/i18n-strings.js":
                    return self.send_bytes((game_script(project.root) + i18n.script()).encode(), "text/javascript; charset=utf-8")
                if path == "/api/history":
                    return self.send_json({"last": shown(fsio.last_saved(history)), "next": shown(fsio.next_redo(history))})
                if path == "/api/maps/own-tileset":
                    return self.send_json(tilesetmod.own_tileset_maps(project))
                if path == "/api/maps":
                    out = []
                    rm = {}
                    for sc in scenes().scenes:
                        rm.setdefault(sc["layered_row"], sc["id"])
                    for n, m in sorted(project.maps.items()):
                        first = next((rm[r["row"]] for r in [m.resources] + m.alternates if r and r["row"] in rm), None)
                        out.append({
                            "label": names.scene_label(first) if first is not None else None,
                            "number": n,
                            "folder": os.path.basename(m.folder),
                            "tileset": m.tileset,
                            "palette": m.palette,
                            "size": list(m.size),
                        })
                    return self.send_json(out)
                m = re.fullmatch(r"/api/map/(\w+)", path)
                if m and m.group(1) in project.maps:
                    try:
                        return self.send_json(map_json(m.group(1)))
                    except Exception as e:  # noqa: BLE001  a damaged file: say which, and the way back
                        traceback.print_exc()
                        folder = os.path.relpath(project.maps[m.group(1)].folder, project.root)
                        return self.send_json({"damaged": True, "error": tr(
                                                   "This place's files can't be read ({folder}). "
                                                   "Reset place puts them back as the original game has them, or use "
                                                   "Undo if a recent save caused this.", folder=folder),
                                               "detail": f"{type(e).__name__}: {e}"}, 409)
                if path == "/api/names":
                    return self.send_json(names.client_tables())
                # The Sprites page (gsmap/sprites.py).
                if path == "/api/sprites":
                    sp = spritesmod.Sprites(project.root)
                    return self.send_json({"sprites": sp.summary(), "palette": sp.palette(),
                                           "names": {str(k): v.get("name") for k, v in names.sprites.items()},
                                           "can_add": sp.can_add()})
                m = re.fullmatch(r"/api/sprite/(\d+)", path)
                if m:
                    sp = spritesmod.Sprites(project.root)
                    try:
                        info = sp.info(int(m.group(1)))
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 404)
                    return self.send_json({**info, "colours": sp.colours_used(info["id"])})
                m = re.fullmatch(r"/api/sprite/(\d+)/frame/(\d+)\.png", path)
                if m:
                    try:
                        body = spritesmod.Sprites(project.root).frame_png(int(m.group(1)), int(m.group(2)))
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 404)
                    return self.send_bytes(body, "image/png")
                m = re.fullmatch(r"/api/sprite/(\d+)/animations", path)
                if m:
                    try:
                        return self.send_json(spritesmod.Sprites(project.root).animations(int(m.group(1))))
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 404)
                if path == "/api/sprites/compare":
                    q = parse_qs(urlsplit(self.path).query).get("ids", [""])[0]
                    try:
                        ids = [int(x) for x in q.split(",") if x.strip()][:24]
                        return self.send_json(spritesmod.Sprites(project.root).compare(ids))
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 404)
                m = re.fullmatch(r"/api/sprite/(\d+)/slot/(\d+)\.gif", path)
                if m:
                    try:
                        body = spritesmod.Sprites(project.root).slot_gif(int(m.group(1)), int(m.group(2)))
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 404)
                    return self.send_bytes(body, "image/gif")
                m = re.fullmatch(r"/api/sprite/(\d+)/sheet\.png", path)
                if m:
                    try:
                        body = spritesmod.Sprites(project.root).sheet_png(int(m.group(1)))
                    except ValueError:
                        body = None
                    if body is None:
                        return self.send_json({"error": "no pictures"}, 404)
                    return self.send_bytes(body, "image/png")
                # The Images page (gsmap/images.py): the game's other pictures.
                if path == "/api/images":
                    return self.send_json({"images": imagesmod.Images(project.root).list()})
                if path in ("/api/image", "/api/image.png", "/api/image/pixels"):
                    rel = parse_qs(urlsplit(self.path).query).get("path", [""])[0]
                    im = imagesmod.Images(project.root)
                    try:
                        if path == "/api/image.png":
                            return self.send_bytes(im.png(rel), "image/png")
                        if path == "/api/image/pixels":
                            return self.send_json(im.pixels(rel))
                        return self.send_json(im.info(rel))
                    except (ValueError, OSError) as e:
                        return self.send_json({"error": str(e)}, 404)
                # The Colours panel (static/paledit.js, gsmap/palettes.py).
                if path == "/api/palettes/world":
                    return self.send_json({"sets": palettesmod.world_sets()})
                if path in ("/api/palette", "/api/palette.png", "/api/palette/slots.png", "/api/palette/preview.png"):
                    q = parse_qs(urlsplit(self.path).query)
                    target = q.get("target", [""])[0]
                    pal = palettesmod.Palettes(project.root, project, scenes())
                    try:
                        if path == "/api/palette.png":
                            return self.send_bytes(pal.picture(target), "image/png")
                        if path == "/api/palette/preview.png":
                            # A battle sprite or portrait in its colours (Palettes.preview).
                            return self.send_bytes(pal.preview(target), "image/png")
                        if path == "/api/palette/slots.png":
                            # Which colour each pixel of the panel's preview is (Palettes.slots).
                            sprite, frame = q.get("sprite", [""])[0], q.get("frame", ["0"])[0]
                            return self.send_bytes(pal.slots(target, int(sprite) if sprite.isdigit() else None,
                                                             int(frame) if frame.isdigit() else 0), "image/png")
                        return self.send_json(pal.describe(target))
                    except (ValueError, OSError) as e:
                        return self.send_json({"error": str(e)}, 404)
                # The pixel editor (static/pixeledit.js): a sprite's picture, a block's tiles.
                m = re.fullmatch(r"/api/sprite/(\d+)/pixels/(\d+)", path)
                if m:
                    try:
                        return self.send_json(spritesmod.Sprites(project.root).pixels(int(m.group(1)), int(m.group(2))))
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 404)
                m = re.fullmatch(r"/api/map/(\w+)/block/(\d+)/tiles", path)
                if m and m.group(1) in project.maps:
                    q = parse_qs(urlsplit(self.path).query)
                    try:
                        return self.send_json(tilesetmod.block_tiles(project, project.maps[m.group(1)], int(m.group(2)),
                                                                     int(q.get("layer", ["0"])[0])))
                    except (ValueError, OSError) as e:
                        return self.send_json({"error": str(e)}, 404)
                m = re.fullmatch(r"/api/asset/item/(\d+)\.png", path)
                if m:
                    return self.send_bytes(names.item_icon_png(int(m.group(1))), "image/png")
                m = re.fullmatch(r"/api/asset/sprite/(\d+)\.png", path)
                if m:
                    body = names.sprite_png(int(m.group(1)))
                    if body is None:
                        return self.send_json({"error": "no preview"}, 404)
                    return self.send_bytes(body, "image/png")
                m = re.fullmatch(r"/api/map/(\w+)/legend", path)
                if m and m.group(1) in project.maps:
                    info = project.maps[m.group(1)]
                    rows = info.gmaps_rows()
                    lg = names.map_legend(scenes().for_rows(rows), scenes())
                    # only codes this map actually uses (overlays share event tables)
                    present = {v for row in project.load_grid(info, "collision").cells for v in row}
                    return self.send_json({str(k): v for k, v in lg.items() if k in present})
                if path == "/api/scenes":
                    return self.send_json(scene_summary())
                m = re.fullmatch(r"/api/scene-overlay/([0-9a-f]+)/entrances", path)
                if m:
                    return self.send_json(entrance_numbers(int(m.group(1), 16)))
                if path == "/api/world":
                    w = world()
                    places = worldmod.world_places(w, project, scenes(), names)
                    return self.send_json({"places": places,
                                           "regions": worldmod.region_names(w, places, names),
                                           "blocks": len(w.block_tiles),
                                           "icon_sprites": worldmod.icon_sprites(project, scenes(), names),
                                           "model": worldmod.model()})
                if path == "/api/world/model":
                    return self.send_json(worldmod.model())
                if path == "/api/world/encounters":
                    w = world()
                    try:
                        enc = Encounters(project.root)
                    except (OSError, ValueError) as e:
                        return self.send_json({"error": tr("Can't read the world map's battles: {why}", why=e)}, 409)
                    places = worldmod.world_places(w, project, scenes(), names)
                    return self.send_json({"regions": enc.regions(worldmod.region_names(w, places, names)),
                                           "formations": enc.formation_choices()})
                m = re.fullmatch(r"/api/world/(chunk|walk|kind)/(\d+)/(\d+)\.png", path)
                if m:
                    what, cx, cy = m.group(1), int(m.group(2)), int(m.group(3))
                    if not (0 <= cx < worldmod.chunks() and 0 <= cy < worldmod.chunks()):
                        return self.send_json({"error": "no such chunk"}, 404)
                    w = world()
                    make = {"chunk": lambda: w.render_chunk(cx, cy), "walk": lambda: w.render_walk(cx, cy),
                            "kind": lambda: w.render_kind(cx, cy, KIND_COLOURS if w.region_sets is None
                                                          else worldmod.region_colours())}[what]
                    return self.send_bytes(cache.get(("world", what, cx, cy), lambda: png(make())), "image/png")
                m = re.fullmatch(r"/api/world/cells/(\d+)/(\d+)", path)
                if m:
                    return self.send_json(world().chunk_cells(int(m.group(1)), int(m.group(2))))
                m = re.fullmatch(r"/api/world/atlas/([01])\.png", path)
                if m:
                    li = int(m.group(1))
                    cols = max(8, min(64, int(parse_qs(urlsplit(self.path).query).get("cols", ["64"])[0])))
                    return self.send_bytes(cache.get(("world", "atlas", li, cols),
                                                     lambda: png(worldmod.block_atlas(world(), li, cols))), "image/png")
                m = re.fullmatch(r"/api/connections/(\d+)", path)
                if m:
                    # The index reads every exit table; rebuild it only after writes.
                    if state.get("conn") is None:
                        state["conn"] = Connections(project, scenes(), names)
                    return self.send_json(state["conn"].around(int(m.group(1)), project.row_to_map()))
                m = re.fullmatch(r"/api/map/(\w+)/events", path)
                if m and m.group(1) in project.maps:
                    q = parse_qs(urlsplit(self.path).query)
                    try:
                        sid = int(q["scene"][0])
                    except (KeyError, ValueError):
                        return self.send_json({"error": "no scene given"}, 400)
                    sc_ = scene_by_id(sid)
                    if sc_ is None:
                        return self.send_json({"error": "no such scene"}, 404)
                    ee = EventEditor(project, scenes(), names)
                    try:
                        d = ee.describe(project.maps[m.group(1)], sid, q.get("table", [None])[0])
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 409)
                    d["shared_with"] = [names.scene_label(s_["id"]) for s_ in scenes().scenes
                                        if s_["overlay"] == sc_["overlay"] and s_["id"] != sc_["id"]]
                    d["regions"] = ee.regions(sid)
                    return self.send_json(d)
                if path == "/api/flags":
                    fn = read_flag_names(project.root)
                    return self.send_json({"flags": [{"flag": k, "label": flag_label(k, fn)} for k in sorted(fn)],
                                           "search_targets": search_targets()})
                if path == "/api/update":
                    # A newer game source this editor was tested with, if this copy can take it.
                    job = state.get("update")
                    return self.send_json({"offer": None if job and job.ok else update.offer(project.root),
                                           "running": bool(job and not job.done), "updated": bool(job and job.ok)})
                if path == "/api/update/status":
                    job = state.get("update")
                    if not job:
                        return self.send_json({"done": True, "ok": None, "log": [], "next": 0})
                    return self.send_json(job.status(int(parse_qs(urlsplit(self.path).query).get("since", ["0"])[0])))
                if path == "/api/export/status":
                    job = state.get("export")
                    if not job:
                        return self.send_json({"done": True, "ok": None, "log": [], "next": 0})
                    since = int(parse_qs(urlsplit(self.path).query).get("since", ["0"])[0])
                    return self.send_json({"done": job["done"], "ok": job["ok"], "error": job["error"],
                                           "result": job["result"], "log": job["log"][since:], "next": len(job["log"])})
                if path == "/api/check":
                    with write_lock:  # a consistent view, not half a save
                        return self.send_json({"issues": Checker(project, scenes(), names).run()})
                m = re.fullmatch(r"/api/map/(\w+)/doors", path)
                if m and m.group(1) in project.maps:
                    doors = DoorEditor(project, scenes(), names).list(project.maps[m.group(1)])
                    return self.send_json({str(k): v for k, v in doors.items()})
                m = re.fullmatch(r"/api/scene/(\d+)/battles", path)
                if m:
                    sc = scene_by_id(int(m.group(1)))
                    if sc is None:
                        return self.send_json({"error": "no such scene"}, 404)
                    try:
                        enc = Encounters(project.root)
                    except (OSError, ValueError) as e:
                        return self.send_json({"error": tr("Can't read the game's battles: {why}", why=e)}, 409)
                    fnames = read_flag_names(names.root)
                    by_name = {s["name"]: s["id"] for s in scenes().scenes}
                    return self.send_json({
                        "battles": enc.scene_battles(sc["name"], lambda f: flag_label(f, fnames),
                                                     lambda s: names.scene_label(by_name[s]) if s in by_name else s),
                        "formations": enc.formation_choices()})
                m = re.fullmatch(r"/api/scene/(\d+)/arrivals", path)
                if m:
                    sid = int(m.group(1))
                    rm = project.row_to_map()
                    sc = scene_by_id(sid)
                    if sc is None:
                        return self.send_json({"error": "no such scene"}, 404)
                    info = project.maps.get(rm.get(sc["layered_row"]))
                    return self.send_json({
                        "scene": sid, "label": names.scene_label(sid),
                        "map": info.number if info else None,
                        "bounds": info.bounds if info else None,
                        "arrivals": [dict(a, sz=a["z"] - project.ground_height(info, a["x"], a["z"]) if info else a["z"])
                                     for a in DoorEditor(project, scenes(), names).entrances(sid)],
                    })
                # Moving colours (gsmap/cycles.py): the place's own colour cycles.
                m = re.fullmatch(r"/api/map/(\w+)/cycles", path)
                if m and m.group(1) in project.maps:
                    try:
                        return self.send_json(cyclesmod.Cycles(project, scenes()).read(project.maps[m.group(1)]))
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 409)
                # Tile animations (gsmap/tileanim.py): the place's, a copy's tiles, a sheet to pick from.
                m = re.fullmatch(r"/api/map/(\w+)/animations", path)
                if m and m.group(1) in project.maps:
                    info = project.maps[m.group(1)]
                    d = tileanimmod.TileAnimations(project).read(info)
                    res = info.resources or {}
                    d["sheets"] = [k for k, label in (("d", res.get("sheet_d")),) + tuple(
                        (str(b + 1), lab) for b, lab in enumerate(res.get("blocks") or [])) if project.label_path(label)]
                    # ?for=<place>: being copied there, its copies matched to that place's tiles.
                    target = parse_qs(urlsplit(self.path).query).get("for", [None])[0]
                    if target in project.maps and d["editable"]:
                        d["adapted"] = tileanimmod.TileAnimations(project).adapt(info, project.maps[target],
                                                                                 d["animations"])
                    return self.send_json(d)
                m = re.fullmatch(r"/api/map/(\w+)/animation-copy\.png", path)
                if m and m.group(1) in project.maps:
                    q = parse_qs(urlsplit(self.path).query)
                    try:
                        value, count, dest = (int(q.get(k, ["0"])[0]) for k in ("value", "count", "dest"))
                    except ValueError:
                        return self.send_json({"error": "bad copy"}, 404)
                    return self.send_bytes(tileanimmod.TileAnimations(project).copy_png(
                        project.maps[m.group(1)], value, max(1, min(64, count)), dest), "image/png")
                m = re.fullmatch(r"/api/map/(\w+)/animation-sheet\.png", path)
                if m and m.group(1) in project.maps:
                    q = parse_qs(urlsplit(self.path).query)
                    info = project.maps[m.group(1)]
                    # Drawn in the colours the place shows tile `dest` with.
                    which, dest = q.get("which", ["d"])[0], q.get("dest", ["0"])[0]
                    row = str(tileanimmod.TileAnimations(project).row_at(info, int(dest))) if dest.isdigit() else ""
                    res = info.resources or {}
                    label = res.get("sheet_d") if which == "d" else (
                        (res.get("blocks") or [None] * 3)[int(which) - 1] if which in ("1", "2", "3") else None)
                    sheet = project.label_path(label)
                    if not sheet or not row.isdigit():
                        return self.send_json({"error": "no such sheet"}, 404)
                    try:
                        palette = project.palette_rows(info)
                    except FileNotFoundError:
                        return self.send_json({"error": "no colours"}, 404)
                    img = project._sheet_rgba(sheet, min(int(row), len(palette) - 1), palette)
                    return self.send_bytes(png(img), "image/png")
                m = re.fullmatch(r"/api/map/(\w+)/render\.png", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    # ?row=R: drawn with another of its gMaps rows (the colours it switches to).
                    row = parse_qs(urlsplit(self.path).query).get("row", [""])[0]
                    try:
                        info = project.variant(project.maps[n], int(row) if row else None)
                    except (KeyError, ValueError):
                        return self.send_json({"error": "no such row"}, 404)
                    if info is project.maps[n]:
                        row = ""  # its own row: the same picture, kept once
                    body = cache.get(("render", n) + ((int(row),) if row else ()), lambda: png(project.render(info)))
                    return self.send_bytes(body, "image/png")
                if path == "/api/atlas":
                    data = atlasmod.cached_build(
                        project, scenes(), names, setupmod.CACHE, i18n.current(),
                        lambda: worldmod.world_places(world(), project, scenes(), names))
                    warm_thumbs()
                    saved = setupmod.load_settings().get("atlas") or {}
                    out = dict(data, maps=[dict(m, **({"x": saved[m["map"]][0], "y": saved[m["map"]][1],
                                                        "moved": True} if m["map"] in saved else {}))
                                           for m in data["maps"]])
                    return self.send_json(out)
                m = re.fullmatch(r"/api/map/(\w+)/thumb\.png", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    body = cache.get(("thumb", n, atlasmod.thumb_path(project, setupmod.CACHE, n)),
                                     lambda: atlasmod.thumb(project, setupmod.CACHE, n))
                    return self.send_bytes(body, "image/png")
                m = re.fullmatch(r"/api/map/(\w+)/chests", path)
                if m and m.group(1) in project.maps:
                    # The Lost Age's chests don't need the scene overlays (gsmap.treasure).
                    return self.send_json(ChestEditor(project, None if layout.GAME == "tla" else scenes(), names)
                                          .list(project.maps[m.group(1)]))
                if path == "/api/summons":
                    # What a summon tablet can teach (The Lost Age; none elsewhere).
                    from gsmap.treasure import TreasureEditor
                    return self.send_json(TreasureEditor(project, names).summons() if layout.SUMMON_NAMES else [])
                m = re.fullmatch(r"/api/map/(\w+)/scenes", path)
                if m and m.group(1) in project.maps:
                    return self.send_json(map_scenes(m.group(1)))
                m = re.fullmatch(r"/api/map/(\w+)/atlas/(\d)\.png", path)
                if m and m.group(1) in project.maps:
                    n, base = m.group(1), int(m.group(2))
                    info = project.maps[n]
                    body = cache.get(("atlas", n, base), lambda: png(project.metatile_atlas(info, base)))
                    return self.send_bytes(body, "image/png")
                if path.startswith("/api/"):
                    return self.send_json({"error": "not found"}, 404)
            except DamagedFile as e:
                return self.send_json({"error": str(e)}, 409)
            except Exception as e:  # report, don't kill the server
                traceback.print_exc()
                return self.send_json({"error": tr("Something went wrong in the editor. Your files are unchanged."),
                                       "detail": f"{type(e).__name__}: {e}"}, 500)
            return super().do_GET()

        def do_POST(self):
            if not host_allowed(self.headers, local_only):
                return self.send_json({"error": "forbidden"}, 403)
            i18n.begin(self.headers)
            path = self.path.split("?")[0]
            framed = re.match(r"/api/map/(\w+)", path)
            if framed and framed.group(1) in project.maps and project.refresh(project.maps[framed.group(1)]):
                cache.drop(lambda k: True)  # resized, or a resize undone: pictures of it are another size now
            if not self.authorized() or self.authorized() == "query":
                return self.send_json({"error": "forbidden"}, 403)
            # Writes must come from the editor page itself: a custom header
            # (cross-site pages cannot send one without CORS, which we never
            # allow) and, when the browser sends it, a same-host Origin.
            origin = self.headers.get("Origin")
            host_header = self.headers.get("Host", "")
            if self.headers.get("X-GSMap") != "1" or (origin and urlsplit(origin).netloc != host_header):
                return self.send_json({"error": "cross-site write refused"}, 403)
            if layout.GAME != my_game:
                return self.send_json({"error": tr("The editor switched to the other game. Reload this page.")}, 409)
            # While the game source is being updated, and after (until the editor is
            # reopened on the new version), nothing may change it.
            job = state.get("update")
            # After an update only a restart (the game menu, or the update's own) gets through.
            allowed = ("/api/language", "/api/update/start") + (("/api/game",) if job and job.ok else ())
            if job and (not job.done or job.ok) and path not in allowed:
                return self.send_json({"error": tr("The game source is being updated. Wait for it to finish.")
                                       if not job.done else tr("The game source was updated. Quit the app and open it again.")}, 409)
            state["conn"] = None  # links may change
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > MAX_REQUEST:
                    return self.send_json({"error": tr("That file is too big.")}, 413)
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    body = None
                if not isinstance(body, dict):
                    return self.send_json({"error": "the request isn't a JSON object"}, 400)
                if path == "/api/update/start":
                    job, export = state.get("update"), state.get("export")
                    if job and not job.done:
                        return self.send_json({"error": tr("The update is already running.")}, 409)
                    if job and job.ok:
                        return self.send_json({"error": tr("The game source was updated. Quit the app and open it again.")}, 409)
                    if export and not export["done"]:
                        return self.send_json({"error": tr("Wait for the export to finish first.")}, 409)
                    with write_lock:  # not halfway through a save
                        state["update"] = update.Update(project.root, on_done=forget_update)
                    return self.send_json({"ok": True})
                if path == "/api/game":
                    game = body.get("game")
                    if game not in layout.games(project.root):
                        return self.send_json({"error": tr("This version of the game source can't be edited for that game yet.")}, 400)
                    # restart: the same game started over, as after an update.
                    if game == layout.GAME and not body.get("restart"):
                        return self.send_json({"ok": True, "go": "/"})
                    if not switch_game:
                        return self.send_json({"error": tr("This copy of the editor can't switch games.")}, 409)
                    job = state.get("update")
                    if (job and not job.done) or (state.get("export") and not state["export"]["done"]):
                        return self.send_json({"error": tr("Wait for the running job to finish first.")}, 409)
                    with write_lock:  # not halfway through a save
                        settings = setupmod.load_settings()
                        settings["game"] = game
                        setupmod.save_settings(settings)
                        return self.send_json({"ok": True, "go": switch_game(game)})
                if path == "/api/language":
                    try:
                        i18n.choose(body.get("lang"))
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 400)
                    return self.send_json({"ok": True})
                m = re.fullmatch(r"/api/map/(\w+)/edits", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    with writing(N_("moving a chest") if body.get("markers") and not body.get("edits") else N_("your painting"), n):
                        try:
                            result = project.apply_edits(
                                project.maps[n], body.get("edits", []), body.get("markers", []), body.get("shapes"), body.get("shapes_base")
                            )
                        except ValueError as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        here = project.maps[n]
                        same = {o.number for o in project.maps.values()
                                if o.grid_path() == here.grid_path()
                                or o.source("SHAPES", "shapes.tsv") == here.source("SHAPES", "shapes.tsv")}
                        cache.drop(lambda k: k[1] in same and k[0] != "atlas")  # tiles are unchanged
                    result["saved"] = [os.path.relpath(s, project.root) for s in result["saved"]]
                    return self.send_json(result)
                if path == "/api/scene-table" and body.get("symbol") == map_entrances.SYMBOL:
                    info = project.maps.get(str(body.get("map")))
                    if info is None or map_entrances.scene_folder(info) != info.folder:
                        return self.send_json({"error": tr("This place keeps no arrival points of its own.")}, 409)
                    with writing(N_("a scene table change"), info.number):
                        try:
                            map_entrances.save_entrances(info, body["rows"])
                        except (ValueError, KeyError, TypeError) as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        cache.drop(lambda k: k[0] == "walk")  # arrival points may have moved
                    return self.send_json({"ok": True})
                if path in ("/api/scene-table", "/api/scene-table/revert"):
                    ovl, sym = int(body["overlay"]), body["symbol"]
                    o = scenes().overlay(ovl)
                    t = o.tables.get(sym)
                    forgetting = path.endswith("/revert") and Overrides(project.root).get(ovl, sym) is not None
                    if not forgetting and (t is None or not t["editable"]):
                        return self.send_json({"error": tr("{table} is not an editable table", table=sym)}, 409)
                    with writing(N_("a scene table change"), body.get("map")):
                        ov = Overrides(project.root)
                        if path.endswith("/revert"):
                            ov.remove(ovl, sym)
                        else:
                            # What the page was told about people on scene points isn't table data.
                            body["rows"] = [{k: v for k, v in r.items() if k not in ("point", "px", "pz", "point_shared")}
                                            if isinstance(r, dict) else r for r in body["rows"]]
                            try:
                                validate_rows(t["kind"], body["rows"])
                            except (ValueError, KeyError, TypeError) as e:
                                fsio.abort()
                                return self.send_json({"error": str(e)}, 409)
                            ov.set(ovl, sym, t["kind"], body["rows"])
                        ov.save()
                        summary = generate(project.root, scenes(), ov)
                        cache.drop(lambda k: k[0] == "walk")  # arrival points may have moved
                    return self.send_json({"ok": True, **summary})
                m = re.fullmatch(r"/api/map/(\w+)/chest", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    ce = ChestEditor(project, None if layout.GAME == "tla" else scenes(), names)
                    x, z, action = int(body["x"]), int(body["z"]), body.get("action")
                    with writing({"add": N_("adding a chest"), "remove": N_("removing a chest")}.get(action, N_("a chest change")), n):
                        try:
                            if action == "add":
                                r = ce.add(project.maps[n], x, z, body.get("contents", {}))
                            elif action == "contents":
                                r = ce.set_contents(project.maps[n], x, z, body.get("contents", {}))
                            elif action == "remove":
                                r = ce.remove(project.maps[n], x, z)
                            else:
                                return self.send_json({"error": "unknown chest action"}, 400)
                        except ValueError as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        drop_scene_change(n)
                    return self.send_json({"ok": True, **r})
                if path in ("/api/history/undo", "/api/history/redo"):
                    redo = path.endswith("redo")
                    with write_lock:
                        entry = fsio.next_redo(history) if redo else fsio.last_saved(history)
                        label = (fsio.redo_last if redo else fsio.undo_last)(history, project.root)
                        forget_loaded()
                        names.sprites = read_sprites(project.root)  # a new sprite undone, or back
                    return self.send_json({"ok": True, "label": i18n.translate(label) if label else None,
                                           "where": (entry or {}).get("where") if label else None,
                                           "last": shown(fsio.last_saved(history)), "next": shown(fsio.next_redo(history))})
                m = re.fullmatch(r"/api/map/(\w+)/walk(/check)?", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    try:
                        w = walk_for(n, int(body["scene"]), body.get("table"), body.get("edits") or (), body.get("shapes") or ())
                    except (KeyError, ValueError, StopIteration, IndexError, TypeError) as e:  # a bad unsaved edit too
                        return self.send_json({"error": tr("Can't work out where people can walk here: {why}", why=e)}, 409)
                    if not m.group(2):
                        return self.send_json({"size": [w.w, w.h], "cells": w.cells(), "slide": bool(w.slide),
                                               "arrivals": len(w.starts), "layers": w.layer_cells()})
                    x, z, actor = int(body["x"]), int(body["z"]), body.get("actor")
                    problems, notes = w.review(x, z, actor)
                    out = {"problems": problems, "notes": notes, "nearest": None, "level": None}
                    if problems:
                        near = w.nearest_good(x, z, actor)
                        out["nearest"] = {"x": near[0], "z": near[1]} if near else None
                        if any(p["kind"] == "cut" for p in problems):
                            out["level"] = w.level(x, z, flat_shapes(project, project.maps[n]))
                    return self.send_json(out)
                m = re.fullmatch(r"/api/map/(\w+)/reset", path)
                if m and m.group(1) in project.maps:
                    with writing(N_("resetting a place"), m.group(1)):
                        try:
                            r = reset_map(project, scenes(), names, project.maps[m.group(1)], setupmod.load_settings(),
                                          bool(body.get("shared")))
                        except ValueError as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        forget_loaded()
                    return self.send_json({"ok": True, **r})
                m = re.fullmatch(r"/api/map/(\w+)/(resize|move-area)", path)
                if m and m.group(1) in project.maps:
                    info = project.maps[m.group(1)]
                    try:
                        if m.group(2) == "resize":
                            sides = [int(body.get(k, 0)) for k in ("left", "top", "right", "bottom")]
                            if body.get("dry"):
                                plan = reshapemod.plan_resize(project, scenes(), info, *sides)
                                return self.send_json({"ok": True, "size": plan["size"],
                                                       "code": sum(len(v) for v in plan["code"].values()),
                                                       "trouble": reshapemod.code_trouble(plan["problems"]),
                                                       "moves": sum(g["moves"] for g in plan["windows"])})
                            with writing(N_("resizing a place"), m.group(1)):
                                try:
                                    plan = reshapemod.resize(project, scenes(), info, *sides)
                                except (ValueError, TypeError):
                                    fsio.abort()
                                    raise
                            cache.drop(lambda k: True)
                            return self.send_json({"ok": True, "size": plan["size"]})
                        with writing(N_("moving an area"), m.group(1)):
                            try:
                                r = reshapemod.move_area(project, scenes(), info, *[int(body[k]) for k in
                                                         ("x", "y", "w", "h", "dx", "dy")], carry=bool(body.get("carry", True)))
                            except (ValueError, TypeError, KeyError):
                                fsio.abort()
                                raise
                        cache.drop(lambda k: True)
                        return self.send_json({"ok": True, "moved": r["moved"], "code": len(r["code"])})
                    except (ValueError, TypeError, KeyError) as e:
                        return self.send_json({"error": str(e)}, 409)
                if path == "/api/world/reset":
                    with writing(N_("resetting the world map"), "world"):
                        try:
                            r = reset_world(project, scenes(), names, setupmod.load_settings())
                        except ValueError as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        forget_loaded()
                    return self.send_json({"ok": True, **r})
                if path == "/api/world/edits":
                    with writing(N_("world map painting"), "world"):
                        w = world()
                        try:
                            before = worldmod.apply_world_edits(w, body.get("edits", []))
                        except ValueError as e:
                            fsio.abort()
                            state["world"] = None  # drop the half-applied copy
                            return self.send_json({"error": str(e)}, 409)
                        touched = {(int(e["gx"]) // 16, int(e["gy"]) // 16) for e in body.get("edits", [])}
                        cache.drop(lambda k: k[0] == "world" and k[1] in ("chunk", "walk", "kind") and (k[2], k[3]) in touched)
                    return self.send_json({"ok": True, "saved": len(body.get("edits", [])), "before": before})
                if path in ("/api/atlas/move", "/api/atlas/reset"):
                    # Where the atlas draws a map: the editor's own setting, not part of the mod.
                    s = setupmod.load_settings()
                    moved = s.get("atlas") if isinstance(s.get("atlas"), dict) else {}
                    if path.endswith("reset"):
                        moved = {}
                    else:
                        n = str(body.get("map"))
                        if n not in project.maps:
                            return self.send_json({"error": "no such map"}, 400)
                        moved[n] = [int(body["x"]), int(body["y"])]
                    s["atlas"] = moved
                    setupmod.save_settings(s)
                    return self.send_json({"ok": True})
                if path in ("/api/world/encounters", "/api/battles"):
                    world_page = path == "/api/world/encounters"
                    with writing(N_("changing a region's battles") if world_page else N_("changing a place's battles"),
                                 "world" if world_page else body.get("map")):
                        try:
                            changed = Encounters(project.root).set_zone(int(body["zone"]), int(body["rate"]),
                                                                        list(body["groups"]))
                        except (ValueError, KeyError, TypeError, OSError) as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                    return self.send_json({"ok": True, "changed": changed})
                if path == "/api/world/step":
                    a = body.get("action")
                    label = {"add": N_("adding a step spot"), "extend": N_("widening a step spot")}.get(a, N_("removing a step spot"))
                    with writing(label, "world"):
                        w = world()
                        try:
                            gx, gy = int(body["gx"]), int(body["gy"])
                            if a == "add":
                                r = worldmod.add_step(w, project, scenes(), names, gx, gy,
                                                      int(body["target_scene"]), int(body["target_entrance"]))
                            elif a == "remove":
                                r = worldmod.remove_step(w, project, scenes(), names, gx, gy)
                            elif a == "extend":
                                r = worldmod.extend_step(w, project, scenes(), names, gx, gy, int(body["code"]))
                            else:
                                return self.send_json({"error": "unknown step action"}, 400)
                        except (ValueError, KeyError) as e:
                            fsio.abort()
                            state["world"] = None
                            return self.send_json({"error": str(e)}, 409)
                        cache.drop(lambda k: k[0] == "world" and k[1] in ("chunk", "walk", "kind"))
                    return self.send_json({"ok": True, **r})
                if path == "/api/world/icon":
                    de = DoorEditor(project, scenes(), names)
                    actor = int(body.get("actor", 0))
                    label = {"add": N_("adding a town icon"), "remove": N_("removing a town icon")}.get(
                        body.get("action"), N_("a town icon change"))
                    with writing(label, "world"):
                        try:
                            if body.get("action") == "add":
                                r = worldmod.add_icon(world(), project, scenes(), names, int(body["x"]), int(body["z"]),
                                                      int(body["sprite"]), int(body["target_scene"]),
                                                      int(body["target_entrance"]))
                                return self.send_json({"ok": True, **r})
                            if body.get("action") == "remove":
                                r = worldmod.remove_icon(world(), project, scenes(), names, actor)
                                return self.send_json({"ok": True, **r})
                            if body.get("action") == "move":
                                r = worldmod.move_icon(project, scenes(), names, actor, int(body["x"]), int(body["z"]),
                                                       bool(body.get("move_arrivals", True)))
                                return self.send_json({"ok": True, **r})
                            trigger = int(body["trigger"]) if "trigger" in body else worldmod.ICON_TRIGGER + actor
                            r = de.relink_scene(worldmod.WORLD_SCENE, trigger,
                                                int(body["target_scene"]), int(body["target_entrance"]))
                            if "actor" in body or "trigger" not in body:  # an icon, not a step spot
                                # An added icon's pause-map marker follows it (None: the game's own, left alone).
                                marker = worldmod.relink_marker(project, scenes(), names, actor,
                                                                int(body["target_scene"]))
                                if marker is not None:
                                    r["marker"] = marker
                        except (ValueError, KeyError) as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                    return self.send_json({"ok": True, **r})
                m = re.fullmatch(r"/api/map/(\w+)/event", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    ee = EventEditor(project, scenes(), names)
                    a, sid, tbl = body.get("action"), int(body["scene"]), body.get("table")
                    if not tbl and a != "region":  # the Events panel hadn't loaded a story stage yet
                        tbl = ee.describe(project.maps[n], sid)["symbol"]
                    with writing(event_label(a), n):
                        try:
                            if a == "text":
                                r = ee.set_text(sid, tbl, int(body["index"]), body["text"], bool(body.get("raw")), body.get("when"))
                            elif a == "when":
                                r = ee.set_when(sid, tbl, int(body["index"]), body.get("when"))
                            elif a == "talk":
                                r = ee.add_talk(sid, tbl, int(body["actor"]), body["text"], body.get("when"))
                            elif a == "spot":
                                r = ee.add_spot(project.maps[n], sid, tbl, int(body["x"]), int(body["z"]), body["how"],
                                                body["text"], int(body.get("target", 0)), body.get("when"))
                            elif a == "remove":
                                r = ee.remove(project.maps[n], sid, tbl, int(body["index"]))
                            elif a == "person":
                                r = ee.add_person(sid, tbl, int(body["sprite"]), int(body["x"]), int(body["z"]),
                                                  body.get("text"), bool(body.get("wander")), body.get("when"))
                            elif a == "remove-person":
                                r = ee.remove_person(sid, tbl, int(body["actor"]))
                            elif a == "region":
                                r = ee.edit_region(sid, body["region_table"], int(body["index"]), body.get("box"),
                                                   body.get("target"), body.get("when"), bool(body.get("remove")))
                            else:
                                return self.send_json({"error": "unknown event action"}, 400)
                        except (ValueError, KeyError) as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        drop_scene_change(n)
                    return self.send_json({"ok": True, **r})
                m = re.fullmatch(r"/api/map/(\w+)/door", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    de = DoorEditor(project, scenes(), names)
                    action, sid = body.get("action"), int(body["scene"])
                    with writing({"add": N_("adding a door"), "remove": N_("removing a door")}.get(action, N_("a door change")), n):
                        try:
                            if action == "relink":
                                r = de.relink(project.maps[n], sid, int(body["code"]),
                                              int(body["target_scene"]), int(body["target_entrance"]))
                            elif action == "add":
                                r = de.add(project.maps[n], sid, int(body["x"]), int(body["z"]),
                                           int(body["target_scene"]), int(body["target_entrance"]))
                            elif action == "remove":
                                r = de.remove(project.maps[n], sid, int(body["x"]), int(body["z"]))
                            else:
                                return self.send_json({"error": "unknown door action"}, 400)
                        except ValueError as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        drop_scene_change(n)
                    return self.send_json({"ok": True, **r})
                m = re.fullmatch(r"/api/sprite/(\d+)/animations", path)
                if m:
                    anims = body.get("animations")
                    if not isinstance(anims, list) or not all(isinstance(a, list) for a in anims):
                        return self.send_json({"error": "animations must be a list of lists"}, 400)
                    try:
                        with writing(N_("a sprite's animations")):
                            try:
                                numbers = body.get("numbers")
                                if numbers is not None and not isinstance(numbers, list):
                                    raise ValueError("numbers must be a list")
                                report = spritesmod.Sprites(project.root).save_animations(int(m.group(1)), anims, numbers)
                            except ValueError:
                                fsio.abort()
                                raise
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 409)
                    return self.send_json({"ok": True, **report})
                m = re.fullmatch(r"/api/sprite/(\d+)/copy-animation", path)
                if m:
                    try:
                        with writing(N_("an animation copied")):
                            try:
                                report = spritesmod.Sprites(project.root).copy_animation(
                                    int(m.group(1)), int(body.get("number")), int(body.get("from")),
                                    None if body.get("from_number") is None else int(body.get("from_number")))
                            except (ValueError, TypeError):
                                fsio.abort()
                                raise
                    except (ValueError, TypeError) as e:
                        return self.send_json({"error": str(e)}, 409)
                    cache.drop(lambda k: True)
                    return self.send_json({"ok": True, **report})
                if path == "/api/sprites/animation-name":
                    try:
                        with writing(N_("an animation's name")):
                            try:
                                spritesmod.set_animation_name(project.root, int(body.get("number")), body.get("name"),
                                                              body.get("owner") or None)
                            except (ValueError, TypeError):
                                fsio.abort()
                                raise
                    except (ValueError, TypeError) as e:
                        return self.send_json({"error": str(e)}, 409)
                    return self.send_json({"ok": True})
                m = re.fullmatch(r"/api/sprite/(\d+)/copy", path)
                if m:
                    try:
                        with writing(N_("a new sprite")):
                            try:
                                new_id = spritesmod.Sprites(project.root).new_sprite(int(m.group(1)), body.get("name"))
                                if layout.SPRITE_HOOK:  # a row after the game's own: the mod's hook reads it
                                    generate(project.root, scenes(), Overrides(project.root))
                            except ValueError:
                                fsio.abort()
                                raise
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 409)
                    names.sprites = read_sprites(project.root)  # the new one, for Add person
                    return self.send_json({"ok": True, "id": new_id})
                m = re.fullmatch(r"/api/sprite/(\d+)/export", path)
                if m:
                    try:
                        saved = spritesmod.Sprites(project.root).export(int(m.group(1)), os.path.join(EXPORTS, "Sprites"))
                    except (ValueError, OSError) as e:
                        return self.send_json({"error": str(e)}, 409)
                    return self.send_json({"path": saved})
                m = re.fullmatch(r"/api/palette/(save|export|read)", path)
                if m:
                    target = body.get("target") or ""
                    pal = palettesmod.Palettes(project.root, project, scenes())
                    try:
                        if m.group(1) == "export":
                            return self.send_json({"path": pal.export(target, os.path.join(EXPORTS, "Colours"))})
                        if m.group(1) == "read":
                            data = base64.b64decode((body.get("data") or "").split(",", 1)[-1])
                            colours, report = pal.read_picture(target, data)
                            return self.send_json({"colours": colours, **report})
                        kind, key = palettesmod.parse(target)
                        where = key.partition("@")[0] if kind == "place" else "world" if kind == "world" else None
                        with writing(N_("colours"), where):
                            try:
                                report = pal.set_colours(target, body.get("colours"))
                            except (ValueError, OSError):
                                fsio.abort()
                                raise
                    except (ValueError, OSError) as e:
                        return self.send_json({"error": str(e)}, 409)
                    # Project._sheet_rgba's sheets are kept by their colours too: no need to drop them.
                    state["world"] = None
                    cache.drop(lambda k: True)  # whatever was drawn in the old colours, on any page
                    return self.send_json({"ok": True, **report})
                m = re.fullmatch(r"/api/map/(\w+)/cycles", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    with writing(N_("moving colours"), n):
                        try:
                            report = cyclesmod.Cycles(project, scenes()).write(project.maps[n], body.get("cycles"))
                        except (ValueError, OSError) as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                    return self.send_json({"ok": True, **report})  # nothing drawn shows them: no cache to drop
                m = re.fullmatch(r"/api/map/(\w+)/animations/(preview|save)", path)
                if m and m.group(1) in project.maps:
                    n, action = m.groups()
                    anims = tileanimmod.TileAnimations(project)
                    if action == "preview":
                        # Checked as the build would first (tileanim.preview_gif): a huge copy takes long to draw.
                        try:
                            gif = anims.preview_gif(project.maps[n], body.get("animation"))
                        except ValueError as e:
                            return self.send_json({"error": str(e)}, 400)
                        except (AttributeError, KeyError, TypeError):
                            return self.send_json({"error": tr("Those aren't animations.")}, 400)
                        except OSError:
                            gif = None
                        return self.send_json({"gif": gif and "data:image/gif;base64," + base64.b64encode(gif).decode()})
                    with writing(N_("tile animations"), n):
                        try:
                            report = anims.write(project.maps[n], body.get("animations"), own=body.get("own") is True)
                        except (ValueError, OSError) as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        except (AttributeError, KeyError, TypeError):
                            fsio.abort()
                            return self.send_json({"error": tr("Those aren't animations.")}, 400)
                    here = project.maps[n].sources.get("ANIMATION")
                    same = {o.number for o in project.maps.values() if o.sources.get("ANIMATION") == here}
                    cache.drop(lambda k: len(k) > 1 and k[1] in same)  # drawn with the old first frame
                    return self.send_json({"ok": True, **report})
                m = re.fullmatch(r"/api/image/(preview|replace|export)", path)
                if m:
                    action, rel = m.group(1), body.get("path") or ""
                    im = imagesmod.Images(project.root)
                    try:
                        if action == "export":
                            return self.send_json({"path": im.export(rel, os.path.join(EXPORTS, "Images"))})
                        png = base64.b64decode((body.get("png") or "").split(",", 1)[-1])
                        if action == "preview":
                            picture, report = im.preview(rel, png)
                            return self.send_json({**report, "png": "data:image/png;base64,"
                                                   + base64.b64encode(picture).decode()})
                        with writing(N_("a picture")):
                            try:
                                report = im.replace(rel, png)
                            except ValueError:
                                fsio.abort()
                                raise
                        cache.drop(lambda k: True)
                        return self.send_json({"ok": True, **report})
                    except (ValueError, OSError) as e:
                        return self.send_json({"error": str(e)}, 409)
                m = re.fullmatch(r"/api/sprite/(\d+)/(add|remove)-picture", path)
                if m:
                    sid, action = int(m.group(1)), m.group(2)
                    try:
                        with writing(N_("a sprite's pictures")):
                            try:
                                sp = spritesmod.Sprites(project.root)
                                n = sp.add_picture(sid, int(body.get("copy", 0))) if action == "add" \
                                    else sp.remove_last_picture(sid)
                            except (ValueError, TypeError):
                                fsio.abort()
                                raise
                    except (ValueError, TypeError) as e:
                        return self.send_json({"error": str(e)}, 409)
                    cache.drop(lambda k: True)
                    return self.send_json({"ok": True, "picture": n})
                m = re.fullmatch(r"/api/sprite/(\d+)/animation/(\d+)/export", path)
                if m:
                    try:
                        saved = spritesmod.Sprites(project.root).export_gif(int(m.group(1)), int(m.group(2)),
                                                                             os.path.join(EXPORTS, "Sprites"))
                    except (ValueError, OSError) as e:
                        return self.send_json({"error": str(e)}, 409)
                    return self.send_json({"path": saved})
                m = re.fullmatch(r"/api/sprite/(\d+)/(preview|replace|recolour)", path)
                if m:
                    sid, action = int(m.group(1)), m.group(2)
                    sp = spritesmod.Sprites(project.root)
                    try:
                        frame = body.get("frame")
                        frame = int(frame) if isinstance(frame, int) or (isinstance(frame, str) and frame.isdigit()) \
                            else None  # one picture, or the whole strip
                        if action == "preview":
                            png = base64.b64decode((body.get("png") or "").split(",", 1)[-1])
                            picture, report = sp.preview(sid, png, frame, body.get("shape") or "fit",
                                                         bool(body.get("dither")))
                            return self.send_json({**report, "png": "data:image/png;base64,"
                                                   + base64.b64encode(picture).decode()})
                        with writing(N_("a sprite's pictures") if action == "replace" else N_("a sprite's colours")):
                            try:
                                if action == "replace":
                                    png = base64.b64decode((body.get("png") or "").split(",", 1)[-1])
                                    report = sp.replace(sid, png, frame, body.get("shape") or "fit",
                                                        bool(body.get("dither")))
                                else:
                                    report = sp.recolour(sid, body.get("swaps") or {})
                            except ValueError:
                                fsio.abort()
                                raise
                        cache.drop(lambda k: True)  # people drawn with it anywhere
                        return self.send_json({"ok": True, **report})
                    except ValueError as e:
                        return self.send_json({"error": str(e)}, 409)
                # The pixel editor's saves: a sprite's picture, a picture, a block's tiles.
                m = re.fullmatch(r"/api/sprite/(\d+)/pixels/(\d+)", path)
                drawn = None
                if m:
                    label, where = N_("a sprite's pictures"), None
                    drawn = lambda: spritesmod.Sprites(project.root).set_pixels(  # noqa: E731
                        int(m.group(1)), int(m.group(2)), body.get("pixels"))
                elif path == "/api/image/pixels":
                    label, where = N_("a picture"), None
                    drawn = lambda: imagesmod.Images(project.root).set_pixels(  # noqa: E731
                        body.get("path") or "", body.get("pixels"))
                else:
                    m = re.fullmatch(r"/api/map/(\w+)/block/(\d+)/(tiles|separate)", path)
                    if m and m.group(1) in project.maps:
                        info, block, layer_no = project.maps[m.group(1)], int(m.group(2)), int(body.get("layer", 0))
                        where = m.group(1)
                        if m.group(3) == "tiles":
                            label = N_("a block's picture")
                            drawn = lambda: tilesetmod.set_block_tiles(  # noqa: E731
                                project, info, block, layer_no, body.get("tiles"))
                        else:
                            label = N_("a block's own tiles")
                            drawn = lambda: tilesetmod.separate_block(project, info, block, layer_no)  # noqa: E731
                if drawn:
                    try:
                        with writing(label, where):
                            try:
                                report = drawn()
                            except (ValueError, TypeError, OSError):
                                fsio.abort()
                                raise
                    except (ValueError, TypeError, OSError) as e:
                        return self.send_json({"error": str(e)}, 409)
                    project._sheet_cache.clear()
                    cache.drop(lambda k: True)  # whatever drew the old pixels, on any page
                    return self.send_json({"ok": True, **(report or {})})
                m = re.fullmatch(r"/api/map/(\w+)/import-image", path)
                if m and m.group(1) in project.maps:
                    n = m.group(1)
                    data = body.get("png", "")
                    png = base64.b64decode(data.split(",", 1)[-1])
                    with writing(N_("an imported image"), n):
                        try:
                            size = body.get("size")
                            size = (int(size[0]), int(size[1])) if isinstance(size, list) and len(size) == 2 else None
                            report = tilesetmod.import_image(
                                project, project.maps[n], png, int(body.get("layer", 1)),
                                dry_run=not body.get("apply"), size=size, shape=body.get("shape") or "fit",
                                colours=body.get("colours") or "place", dither=bool(body.get("dither")),
                                scenes=scenes(), row=body.get("row"))
                            report["rows"] = tilesetmod.colour_rows(project, scenes(), project.maps[n])
                        except (ValueError, TypeError) as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        if body.get("apply"):
                            same = sharing(n)
                            cache.drop(lambda k: k[1] in same)
                    return self.send_json(report)
                if path == "/api/export":
                    job = state.get("export")
                    if job and not job["done"]:
                        return self.send_json({"error": tr("an export is already running")}, 409)
                    name = (body.get("name") or "").strip()
                    if not name:
                        return self.send_json({"error": tr("give your mod a name")}, 400)
                    # A patch of that name already exported: ask before replacing it.
                    base = patchmod.file_base(EXPORTS, name)
                    keep = body.get("keep")
                    if keep is None and os.path.exists(base + ".bps"):
                        return self.send_json({"exists": os.path.basename(base) + ".bps",
                                               "instead": os.path.basename(patchmod.file_base(EXPORTS, name, True)) + ".bps"})
                    job = claim_job()
                    if job is None:  # another started meanwhile (a double click)
                        return self.send_json({"error": tr("an export is already running")}, 409)

                    def work():
                        try:
                            with write_lock:
                                refresh_mod(playable=False)  # what's shared has no test code in it
                                job["result"] = patchmod.export(
                                    project.root, EXPORTS, os.path.join(setupmod.CACHE, "stock"),
                                    setupmod.build_env(), job["log"].append, name,
                                    body.get("author", ""), body.get("description", ""),
                                    settings=setupmod.load_settings(), ips=bool(body.get("ips")), keep=bool(keep))
                            job["ok"] = True
                        except Exception as e:  # shown to the player, in words
                            job["error"], job["ok"] = str(e), False
                        job["done"] = True
                    threading.Thread(target=work, daemon=True).start()
                    return self.send_json({"ok": True})
                if path == "/api/patcher":
                    job = state.get("export")
                    if job and not job["done"]:
                        return self.send_json({"error": tr("an export or patch is still running")}, 409)
                    data = base64.b64decode(body.get("patch", "").split(",", 1)[-1])
                    rom = body.get("rom")
                    rom = base64.b64decode(rom.split(",", 1)[-1]) if rom else None
                    name = os.path.splitext(os.path.basename(body.get("name", "mod")))[0]
                    job = claim_job()
                    if job is None:
                        return self.send_json({"error": tr("an export or patch is still running")}, 409)

                    def work():
                        try:
                            job["result"] = patchmod.patch_game(
                                project.root, os.path.join(setupmod.CACHE, "stock"), PATCHED,
                                setupmod.build_env(), job["log"].append, data, name, rom,
                                settings=setupmod.load_settings())
                            job["ok"] = True
                        except Exception as e:
                            job["error"], job["ok"] = str(e), False
                        job["done"] = True
                    threading.Thread(target=work, daemon=True).start()
                    return self.send_json({"ok": True})
                if path in ("/api/mod/share", "/api/mod/bring-in"):
                    # A mod's source, for another modder (gsmap/modshare.py).
                    job = state.get("export")
                    if job and not job["done"]:
                        return self.send_json({"error": tr("an export or patch is still running")}, 409)
                    base = patchmod.base_commit(project.root, setupmod.load_settings())
                    if path == "/api/mod/share":
                        name = (body.get("name") or "").strip()
                        if not name:
                            return self.send_json({"error": tr("give your mod a name")}, 400)
                        out = patchmod.file_base(EXPORTS, name) + "-source.zip"
                        try:
                            with write_lock:  # not halfway through a save
                                r = modshare.export(project.root, base, out, name, str(body.get("author") or ""),
                                                    str(body.get("description") or ""))
                        except modshare.Refused as e:
                            return self.send_json({"error": str(e)}, 409)
                        return self.send_json({"ok": True, "path": r["path"], "size": r["size"], "files": len(r["files"]),
                                               "removed": len(r["removed"]), "left_out": r["left_out"][:40],
                                               "left_out_count": len(r["left_out"])})
                    try:
                        data = base64.b64decode(str(body.get("data") or "").split(",", 1)[-1])
                        manifest, files = modshare.read(data)
                        if not body.get("apply"):
                            return self.send_json({"ok": True, **modshare.plan(project.root, base, manifest, files,
                                                                                patchmod.EDITIONS)})
                    except (modshare.Refused, ValueError) as e:
                        return self.send_json({"error": str(e) if isinstance(e, modshare.Refused)
                                               else tr("This file isn't a shared mod, or it's damaged.")}, 409)
                    with writing(N_("bringing in a mod")):
                        try:
                            done = modshare.apply(project.root, base, manifest, files, bool(body.get("replace")),
                                                  patchmod.EDITIONS)
                        except modshare.Refused as e:
                            fsio.abort()
                            return self.send_json({"error": str(e)}, 409)
                        forget_loaded()
                        state["scenes"] = None
                    names.__init__(project.root)  # items, sprites, place names: any may be the mod's
                    return self.send_json({"ok": True, **done})
                if path == "/api/play-file":
                    target = os.path.realpath(body.get("path", ""))
                    if not target.startswith(os.path.realpath(PATCHED) + os.sep) or not os.path.exists(target):
                        return self.send_json({"error": "not a patched game"}, 400)
                    if not host.play(target):
                        return self.send_json({"error": tr("Play needs mGBA, a free GBA emulator: {hint}.", hint=i18n.translate(host.MGBA_HINT))}, 404)
                    return self.send_json({"ok": True})
                if path == "/api/reveal":
                    target = os.path.realpath(body.get("path", ""))
                    if not any(target.startswith(os.path.realpath(d) + os.sep) for d in (EXPORTS, PATCHED)) \
                            or not os.path.exists(target):
                        return self.send_json({"error": "not an exported file"}, 400)
                    host.reveal(target)
                    return self.send_json({"ok": True})
                if path == "/api/build":
                    target = body.get("target", layout.EDITION)
                    if not re.fullmatch(r"(compare-)?(tbs|tla)-(en|ja|de|es|fr|it)", target) or layout.GAME not in target:
                        return self.send_json({"error": "unknown build target"}, 400)
                    with write_lock:
                        return self.send_json(run_build(target, True if body.get("playable") else None))
                if path == "/api/play":
                    rom = os.path.join(project.root, layout.ROM)
                    if not os.path.exists(rom):
                        return self.send_json({"error": tr("Your game hasn't been built yet.")}, 404)
                    if not host.mgba_available():
                        return self.send_json({"error": tr("Play needs mGBA, a free GBA emulator: {hint}, "
                                                           "then press Play again.", hint=i18n.translate(host.MGBA_HINT))}, 404)
                    note = tr("Your game is open in mGBA.")
                    if body.get("scene") is not None:
                        sid = int(body["scene"])
                        sc = scene_by_id(sid)
                        if sc is None:
                            return self.send_json({"error": tr("That place isn't in the game.")}, 400)
                        de = DoorEditor(project, scenes(), names)
                        arrivals = de.entrances(sid)
                        # Scene 0 is the title screen, where a game starts anyway.
                        if sid != 0 and arrivals:
                            n = project.row_to_map().get(sc["layered_row"])
                            info = project.maps.get(n)
                            try:
                                walk = walk_for(n, sid) if info else None
                            except (KeyError, ValueError, StopIteration):
                                walk = None  # the plainer check below still applies
                            arrival, sure = playtest.landing(project, info, arrivals, walk)
                            chosen = body.get("entrance")
                            if chosen is not None:
                                arrival = next((a for a in arrivals if a["entrance"] == int(chosen)), None)
                                if arrival is None:
                                    return self.send_json({"error": tr("That arrival point isn't in this place.")}, 400)
                                sure = True
                            rom = playtest.make_copy(project.root, os.path.join(setupmod.CACHE, "playing"),
                                                     sid, arrival["entrance"])
                            note = tr("Your game is open in mGBA, at {place}, arrival point {n}.",
                                      place=names.scene_label(sid), n=arrival["entrance"])
                            if not sure:
                                note += " " + tr("Every arrival point here looks walled in.")
                            note += " " + tr("If you can't walk, or a story scene gets in the way, pick another with Start at.")
                    if not host.play(rom):
                        return self.send_json({"error": tr("mGBA didn't start: {hint}.", hint=i18n.translate(host.MGBA_HINT))}, 500)
                    return self.send_json({"ok": True, "note": note})
                return self.send_json({"error": "not found"}, 404)
            except DamagedFile as e:
                return self.send_json({"error": str(e)}, 409)
            except Exception as e:
                traceback.print_exc()
                return self.send_json({"error": tr("Something went wrong in the editor, and that action didn't finish."),
                                       "detail": f"{type(e).__name__}: {e}"}, 500)

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.expanduser("~/gs_project/alchemy-port"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument(
        "--host", default="127.0.0.1",
        help="address to listen on; 0.0.0.0 for every network interface",
    )
    ap.add_argument("--game", choices=layout.GAMES,
                    help="tbs (The Broken Seal) or tla (The Lost Age); default: the last one opened")
    ap.add_argument(
        "--token",
        help="access token; generated automatically when --host is not loopback",
    )
    args = ap.parse_args()
    local = args.host in ("127.0.0.1", "localhost", "::1")
    token = args.token or (None if local else secrets.token_urlsafe(16))
    game = args.game or setupmod.load_settings().get("game", "tbs")
    layout.select(game if game in layout.games(args.root) else "tbs")
    problems = preflight.check(args.root)
    if problems:
        print(f"{args.root} doesn't match what this editor expects:", *problems, sep="\n  ")
        raise SystemExit(1)
    project = Project(args.root)
    print(f"{len(project.maps)} maps from {args.root}", flush=True)
    shown = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    suffix = f"/?token={token}" if token else "/"
    print(f"open http://{shown}:{args.port}{suffix}", flush=True)
    if not local:
        print("listening beyond this machine: anyone with the token can use the editor")
    def switch_game(game):
        # Start this server over for the other game, once the answer is sent.
        argv = [a for i, a in enumerate(sys.argv) if a != "--game" and (i == 0 or sys.argv[i - 1] != "--game")]
        argv = [a for a in argv if not a.startswith("--game=")]
        if token and "--token" not in argv:
            argv += ["--token", token]  # the same address keeps working
        threading.Timer(0.3, lambda: os.execv(sys.executable, [sys.executable] + argv + ["--game", game])).start()
        return suffix

    ThreadingHTTPServer((args.host, args.port), make_handler(project, token, local_only=local, switch_game=switch_game)).serve_forever()


if __name__ == "__main__":
    main()
