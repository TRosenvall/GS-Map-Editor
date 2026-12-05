"""The world map's random battles: which enemies each encounter region has.

Read from alchemy (games/tbs/src):
  field/world_map_encounter_rules.c  gWorldMap_EncounterRules: {region, battle
                 environment (-1 any), flag, zone} rows ended by region -1; the
                 first matching row wins. Each region has a zone for open
                 ground and one for its forests.
  field/encounter_zones.c  gEncounterZones: per zone a rate, a level, and up to
                 8 formations with relative chances (weights).
  battle/formations.c  gFormations: up to five kinds of enemy, with the fewest
                 and most of each, as ENEMY_ROW(ENEMY_X).
  include/enemy_ids.h  enum EnemyId, one per enemy row in order; their names
                 are the MsgEnemyName messages of en.po, one per row.

The Lost Age (games/tla) has the same files, with regions named in an enum
inside the rules file and read as a cell's region % 20, the ship's own rules
(gWorldMap_ShipEncounterRules), environments up to 12, places' rules with two
zones, and zones that leave out .rate or .level.

Editing rewrites a zone's initializer in encounter_zones.c in the file's own
layout; zones nobody changes keep their text byte for byte.
"""

import contextlib
import os
import re

from . import layout
from .fsio import atomic_write
from .i18n import N_, tr, translate
from .messages import Messages
from .scenes import enum_pattern

# Paths: layout.ENCOUNTER_ZONES, ENCOUNTER_RULES, ENCOUNTER_RULE_NAMES, SCENE_ENCOUNTER_RULES,
# FORMATIONS and ENEMY_IDS (per game).
MAX_GROUPS = 8   # ENCOUNTER_GROUP_COUNT
FIELDS = {"rate", "level", "formations", "weights"}  # struct EncounterZone, as this editor reads and writes it
# Battle environments (forests: layout.BATTLE_FORESTS). 8 on are The Lost Age's
# (field/map_grid.h, enum BattleEnvironment).
ENVIRONMENTS = {0: N_("no backdrop"), 1: N_("grassland"), 2: N_("forest"), 3: N_("desert"), 4: N_("beach"),
                5: N_("snowfield"), 6: N_("snowy forest"), 7: N_("shallows"), 8: N_("open sea"),
                9: N_("snowy sea"), 10: N_("deep sea"), 11: N_("blizzard"), 12: N_("blizzard forest")}


def _read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as f:
        return f.read()


def _strip_comments(text):
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)


def _skip_comment(text, i):
    """Where the comment starting at i ends, or i when there's none."""
    if text.startswith("//", i):
        end = text.find("\n", i)
        return len(text) if end < 0 else end
    if text.startswith("/*", i):
        end = text.find("*/", i + 2)
        return len(text) if end < 0 else end + 2
    return i


def _read_or_empty(root, rel):
    try:
        return _read(root, rel)
    except OSError:
        return ""


def _constants(root):
    """NAME -> value for the plain-number enum constants and #defines in the
    header that names regions and battle environments."""
    out = {}
    pattern = re.compile(r"^\s*(?:#define\s+)?([A-Z][A-Z0-9_]+)\s*=?\s*(-?(?:0x[0-9a-fA-F]+|\d+))\b", re.M)
    for rel in layout.ENCOUNTER_RULE_NAMES:
        with contextlib.suppress(OSError):
            for name, value in pattern.findall(_read(root, rel)):
                out.setdefault(name, int(value, 0))
    return out


def _label_pattern(name):
    """A regex for a table's name as either version spells it: gWorldMap_EncounterRules,
    or since alchemy d9f01a96fb WorldMapEncounterRules. A tuple names alternatives."""
    if not isinstance(name, str):
        return "(?:" + "|".join(_label_pattern(n) for n in name) + ")"
    bare = name[1:] if re.match(r"g[A-Z]", name) else name
    return ("g?" if bare != name else "") + "_?".join(re.escape(p) for p in bare.split("_"))


def _array_body(text, name):
    """The text between the braces of `name[...] = { ... };`. Braces inside
    comments don't count."""
    m = re.search(rf"\b{_label_pattern(name)}\s*\[[^\]]*\]\s*=\s*\{{", text)
    name = name if isinstance(name, str) else name[0]
    if not m:
        raise ValueError(tr("Can't find {name} in the game source.", name=name))
    depth, i = 1, m.end()
    while depth:
        if i >= len(text):
            raise ValueError(tr("Can't find {name} in the game source.", name=name))
        j = _skip_comment(text, i)
        if j != i:
            i = j
            continue
        c = text[i]
        depth += c == "{"
        depth -= c == "}"
        i += 1
    return m.end(), i - 1


def _entries(text, name):
    """[(start, end)] spans of the top-level { } entries of an array."""
    start, end = _array_body(text, name)
    spans, depth, at = [], 0, None
    i = start
    while i < end:
        c = text[i]
        j = _skip_comment(text, i)
        if j != i:
            i = j
            continue
        if c == "{":
            if depth == 0:
                at = i
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                spans.append((at, i + 1))
        i += 1
    return spans


def _field(entry, name):
    m = re.search(rf"\.{name}\s*=\s*(\{{[^}}]*\}}|[^,}}\n]+)", entry)
    if not m:
        return None
    v = m.group(1).strip()
    return v[1:-1] if v.startswith("{") else v


def _ints(v):
    return [int(x, 0) for x in re.findall(r"-?(?:0x[0-9a-fA-F]+|\d+)", v or "")]


class Encounters:
    def __init__(self, root):
        self.root = root
        self.text = _read(root, layout.ENCOUNTER_ZONES)
        self.zones = [self._zone(self.text[a:b]) for a, b in _entries(self.text, "gEncounterZones")]
        self.rules = self._rules()
        self.scene_rules = self._scene_rules()
        self.enemies = self._enemies()
        self.formations = self._formations()

    # ---- reading -----------------------------------------------------------------

    @staticmethod
    def _zone(entry):
        f = _ints(_field(entry, "formations"))
        w = _ints(_field(entry, "weights"))
        return {"rate": int(_field(entry, "rate") or "0", 0), "level": int(_field(entry, "level") or "0", 0),
                "formations": f, "weights": w + [0] * (len(f) - len(w))}

    def _rules(self):
        """gWorldMap_EncounterRules, then (The Lost Age) the ship's rules,
        each {region, environment, flag, zone, ship}."""
        text = _strip_comments(_read(self.root, layout.ENCOUNTER_RULES))
        out = self._rule_rows(text, "gWorldMap_EncounterRules")
        if layout.SHIP_ENCOUNTER_RULES:
            out += [dict(r, ship=True) for r in self._rule_rows(text, layout.SHIP_ENCOUNTER_RULES)]
        return out

    def _rule_rows(self, text, array):
        start, end = _array_body(text, array)
        # Plain numbers, or (alchemy from 2026-11-13) one {region, environment,
        # flag, zone} per rule with regions and environments by name.
        names = None
        values = []
        try:
            for v in re.findall(r"-?\w+", text[start:end]):
                if re.fullmatch(r"-?(0x[0-9a-fA-F]+|\d+)", v):
                    values.append(int(v, 0))
                else:
                    names = names if names is not None else _constants(self.root)
                    values.append(names[v])
        except KeyError:
            # Named values (a region or zone by name) would shift every rule after them.
            raise ValueError(tr("The world map's battle rules ({path}) aren't plain numbers any more; "
                                "this version of the game source is newer than the editor.", path=layout.ENCOUNTER_RULES)) from None
        out = []
        for i in range(0, len(values) - 3, 4):
            region, env, flag, zone = values[i:i + 4]
            if region == -1:
                break
            out.append({"region": region, "environment": env, "flag": flag, "zone": zone, "ship": False})
        return out

    def _scene_rules(self):
        """gScene_EncounterRules: [{scene (name), entrance, flag, shift, zone}]. On
        entering, the first rule for the scene and arrival point that its flag
        doesn't turn off gives the zones (Encounter_SelectMapZones): encounter
        ground A (walkability 240) takes the zone, or with shift ordinary ground.
        In The Lost Age a rule names two zones: ordinary ground's (a rule with
        shift 1 here) and the second zone, of cells flagged MAP_CELL_SECOND_ZONE
        (a rule with `second`)."""
        try:
            text = _read(self.root, layout.SCENE_ENCOUNTER_RULES)
        except OSError:
            return []
        # The flag is a number, or (since 2026-11-17) its name in flags.h.
        flags = None

        def flag(token):
            nonlocal flags
            try:
                return int(token, 0)
            except ValueError:
                pass
            if flags is None:
                from .names import flag_values
                flags = flag_values(_read_or_empty(self.root, layout.FLAG_NAMES), made_up=False)
            if token not in flags:
                raise ValueError(tr("A place's battle rule uses a story flag the editor can't find: {name}.", name=token))
            return flags[token]

        out = []
        for m in re.finditer(r"^\s*encounter_rule\s+(\w+),\s*(-?\w+),\s*(-?\w+),\s*(\d+),\s*(\d+)", text, re.M):
            if not layout.assembled(text, m.start()):
                continue  # another edition's rule
            rule = {"scene": m.group(1), "entrance": int(m.group(2), 0), "flag": flag(m.group(3))}
            if layout.SCENE_RULE_TWO_ZONES:
                ground, second = int(m.group(4)), int(m.group(5))
                out.append(dict(rule, shift=1, zone=ground))
                if second:
                    out.append(dict(rule, shift=0, zone=second, second=True))
            else:
                out.append(dict(rule, shift=int(m.group(4)), zone=int(m.group(5))))
        return out

    def _zone_view(self, zid):
        zone = self.zones[zid]
        return {"zone": zid, "rate": zone["rate"], "level": zone["level"],
                "groups": [{"formation": f, "weight": w, "label": self.formation_label(f)}
                           for f, w in zip(zone["formations"], zone["weights"])]}

    def scene_battles(self, scene_name, flag_label=None, scene_label=None):
        """The battles of one place: per rule, where they happen (an arrival
        point, a story flag) and its zone, and the other places sharing it."""
        out = []
        for r in self.scene_rules:
            if r["scene"] != scene_name or not r["zone"]:
                continue
            others = sorted({x["scene"] for x in self.scene_rules if x["zone"] == r["zone"] and x["scene"] != scene_name})
            when = []
            if r["entrance"] != -1:
                when.append(tr("arriving at point {n}", n=r["entrance"]))
            if r["flag"] != -1:
                when.append(tr("until {flag} is set", flag=flag_label(r["flag"]) if flag_label else hex(r["flag"])))
            out.append(dict(self._zone_view(r["zone"]),
                            where=tr("On second-zone ground") if r.get("second")
                            else tr("Anywhere you walk") if r["shift"] else tr("On encounter ground A"),
                            when=", ".join(when),
                            shared=[scene_label(s) if scene_label else s for s in others]))
        # The same zone listed once, with every condition it comes under.
        merged = {}
        for b in out:
            m = merged.setdefault(b["zone"], dict(b, when=[]))
            if b["when"] and b["when"] not in m["when"]:
                m["when"].append(b["when"])
        return [dict(b, when="; ".join(b["when"])) for b in merged.values()]

    def _enemies(self):
        text = _strip_comments(_read(self.root, layout.ENEMY_IDS))
        m = re.search(r"enum\s+" + enum_pattern("EnemyId") + r"\s*\{(.*?)\}", text, re.S)
        if not m:
            raise ValueError(tr("Can't find the enemy list ({path}).", path=layout.ENEMY_IDS))
        # Rows in order, each `NAME` or `NAME = ENEMY_ID_FIRST + n`; since
        # 2026-11-17 unused rows are left out, so a gap keeps its number.
        ids, n = [], 0
        for part in m.group(1).split(","):
            e = re.match(r"\s*(\w+)\s*(?:=\s*\w+\s*(?:\+\s*(\d+))?)?\s*$", part)
            if not e:
                continue
            if e.group(2):
                n = int(e.group(2))
            ids += [f"ENEMY_{k:03d}" for k in range(len(ids), n)]
            ids.append(e.group(1))
            n = len(ids)
        try:
            msgs = Messages(self.root)
        except (OSError, ValueError):
            msgs = None
        from .names import _message_block
        names = _message_block(msgs, "MsgEnemyName", len(ids))
        return [{"id": e, "name": names[i] if i < len(names) and names[i] else e.replace("ENEMY_", "").title()}
                for i, e in enumerate(ids)]

    def _formations(self):
        text = _read(self.root, layout.FORMATIONS)
        rows = {e["id"]: i for i, e in enumerate(self.enemies)}
        out, last = [], _array_body(text, "gFormations")[0]
        for a, b in _entries(text, "gFormations"):
            entry = text[a:b]
            # Since 2026-11-25 each row says its number ([12] = {...}), and empty rows are left out.
            at = re.search(r"\[\s*(\d+)\s*\]\s*=\s*$", _strip_comments(text[last:a]))
            last = b
            if at:
                out += [[] for _ in range(int(at.group(1)) - len(out))]
            members = [rows.get(x) for x in re.findall(r"ENEMY_ROW\((\w+)\)", _field(entry, "memberIds") or "")]
            # minCounts and maxCounts since d9f01a96fb
            low = _ints(_field(entry, "minimumCounts") or _field(entry, "minCounts"))
            high = _ints(_field(entry, "maximumCounts") or _field(entry, "maxCounts"))
            out.append([{"enemy": m, "min": low[i] if i < len(low) else 0, "max": high[i] if i < len(high) else 0}
                        for i, m in enumerate(members) if m is not None])
        return out

    def formation_label(self, f):
        """"2 Wild Mushroom", "Vermin, 1–2 Bat": the enemies a formation brings."""
        parts = []
        for m in self.formations[f] if 0 <= f < len(self.formations) else []:
            name = self.enemies[m["enemy"]]["name"]
            lo, hi = m["min"], max(m["min"], m["max"])
            count = "" if lo == hi == 1 else (f"{lo} " if lo == hi else f"{lo}–{hi} ")
            parts.append(count + name)
        return ", ".join(parts) or tr("nobody")

    def regions(self, region_names=None):
        """[{region, name, zones: [{zone, where, rate, level, groups}]}] for the
        world map's encounter regions."""
        out = {}
        for r in self.rules:
            reg = out.setdefault(r["region"], {"region": r["region"], "zones": {}})
            z = reg["zones"].setdefault(r["zone"], {"zone": r["zone"], "environments": []})
            if r["environment"] not in z["environments"]:
                z["environments"].append(r["environment"])
        result = []
        for region, reg in sorted(out.items()):
            zones = []
            for zid, z in reg["zones"].items():
                zone = self.zones[zid]
                forest = all(e in layout.BATTLE_FORESTS for e in z["environments"])
                ship = all(r["ship"] for r in self.rules if r["region"] == region and r["zone"] == zid)
                zones.append({"zone": zid, "where": tr("Aboard the ship") if ship else tr("Forests") if forest
                              else tr("Open ground"),
                              "environments": [translate(ENVIRONMENTS.get(e, N_("any"))) for e in z["environments"]],
                              "rate": zone["rate"], "level": zone["level"],
                              "groups": [{"formation": f, "weight": w, "label": self.formation_label(f)}
                                         for f, w in zip(zone["formations"], zone["weights"])]})
            name = (region_names or {}).get(region) or tr("Region {n}", n=region)
            result.append({"region": region, "name": name, "zones": zones})
        return result

    def formation_choices(self):
        """Every formation a zone could use: [{formation, label}], the empty ones left out."""
        return [{"formation": i, "label": self.formation_label(i)} for i, f in enumerate(self.formations) if f]

    # ---- writing -----------------------------------------------------------------

    def world_zones(self):
        return {r["zone"] for r in self.rules}

    def editable_zones(self):
        """Zones the world map or a place uses for random battles."""
        return self.world_zones() | {r["zone"] for r in self.scene_rules if r["zone"]}

    def _comment_width(self):
        """The width the file's comments are wrapped to: 100 columns since
        alchemy d9f01a96fb, 80 before. A comment breaks a line only where its
        next word wouldn't fit, so every break the file has goes past it.
        Only the zones' own comments (the monsters, inside an entry) count:
        the file is outside clang-format, and since alchemy 1961ac33cc its
        opening comment is wrapped to 80 while the zones' stay at 100."""
        lines = self.text.split("\n")
        breaks = [len(a) + 1 + len(b.strip()[2:].split()[0]) for a, b in zip(lines, lines[1:])
                  if re.match(r"^ {8}//", a) and re.match(r"^ {8}//\s*\S", b)]
        return 100 if breaks and min(breaks) > 100 else 80

    def _monster_comment(self, formations):
        """The comment over a zone's formations: the monsters they bring, by
        English name, first seen first, wrapped as clang-format would."""
        seen = []
        for f in formations:
            for m in self.formations[f] if f < len(self.formations) else []:
                name = self.enemies[m["enemy"]]["name"]
                if name not in seen:
                    seen.append(name)
        if not seen:
            return []
        text = (seen[0] if len(seen) == 1 else ", ".join(seen[:-1]) + " and " + seen[-1]) + "."
        width = self._comment_width()
        out, line = [], "        //"
        for word in text.split(" "):
            if len(line) + 1 + len(word) > width and line != "        //":
                out.append(line)
                line = "        //"
            line += " " + word
        return out + [line]

    def set_zone(self, zone_id, rate, groups):
        """Change a world map zone's rate and its formations with their chances."""
        if zone_id not in self.editable_zones():
            raise ValueError(tr("That isn't a zone of random battles."))
        rate = int(rate)
        if not 0 <= rate <= 100:
            raise ValueError(tr("The rate should be 0 to 100."))
        groups = [(int(g["formation"]), int(g["weight"])) for g in groups]
        if not 1 <= len(groups) <= MAX_GROUPS:
            raise ValueError(tr("A zone has 1 to {n} groups of enemies.", n=MAX_GROUPS))
        for f, w in groups:
            if not (0 < f < len(self.formations) and self.formations[f]):
                raise ValueError(tr("There's no group of enemies {n}.", n=f))
            if not 1 <= w <= 255:
                raise ValueError(tr("Each group's chance should be 1 to 255."))
        zone = self.zones[zone_id]
        new = {"rate": rate, "level": zone["level"], "formations": [f for f, _ in groups], "weights": [w for _, w in groups]}
        if new == zone:
            return False
        spans = _entries(self.text, "gEncounterZones")
        a, b = spans[zone_id]
        lines = ["{"]
        if new["rate"]:
            lines.append(f"        .rate = {new['rate']},")
        if new["level"]:
            lines.append(f"        .level = {new['level']},")
        # Since 2026-11-25 a zone names the monsters its formations bring, in a
        # comment over them: kept when they stay, written anew when they change.
        said = re.findall(r"^[ \t]*//.*$", self.text[a:b].split(".formations")[0], re.M)
        if said and new["formations"] == zone["formations"]:
            lines += [line.rstrip() for line in said]
        elif said:
            lines += self._monster_comment(new["formations"])
        lines.append("        .formations = {" + ", ".join(map(str, new["formations"])) + "},")
        lines.append("        .weights = {" + ", ".join(map(str, new["weights"])) + "},")
        lines.append("    }")
        self.text = self.text[:a] + "\n".join(lines) + self.text[b:]
        self.zones[zone_id] = new
        atomic_write(os.path.join(self.root, layout.ENCOUNTER_ZONES), self.text)
        return True


def restore_zones(root, original, zone_ids):
    """Put these zones back as `original` (encounter_zones.c as the unmodified
    game has it) writes them, every other zone left as it is. How many changed;
    None, with nothing changed, when the two can't be matched: a different
    number of zones, or the original written with fields this source no longer
    has (an older alchemy's file wouldn't build)."""
    text = _read(root, layout.ENCOUNTER_ZONES)
    was, now = _entries(original, "gEncounterZones"), _entries(text, "gEncounterZones")
    if len(was) != len(now):
        return None
    ids = sorted((z for z in zone_ids if 0 <= z < len(now)), reverse=True)  # later spans first: earlier ones stay put
    if any(not set(re.findall(r"\.(\w+)\s*=", original[slice(*was[z])])) <= FIELDS for z in ids):
        return None
    changed = 0
    for z in ids:
        (a, b), (oa, ob) = now[z], was[z]
        if text[a:b] != original[oa:ob]:
            text = text[:a] + original[oa:ob] + text[b:]
            changed += 1
    if changed:
        atomic_write(os.path.join(root, layout.ENCOUNTER_ZONES), text)
    return changed
