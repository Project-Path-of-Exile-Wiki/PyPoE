"""
Module:Game checklist

Overview
===============================================================================

+----------+------------------------------------------------------------------+
| Path     | PyPoE/cli/exporter/poe2wiki/parsers/game.py                      |
+----------+------------------------------------------------------------------+
| Version  | 1.0.0a0                                                          |
+----------+------------------------------------------------------------------+
| Revision | $Id$                  |
+----------+------------------------------------------------------------------+
| Author   | SugarCaned                                                       |
+----------+------------------------------------------------------------------+

Description
===============================================================================

Compares the game data with the wiki modules that map game values by number or
id, and writes a checklist of everything that needs updating:

* Module:Game: item classes, mod domains, mod generation types, rarities,
  characters, ascendancies, cost types, monster categories, cosmetic item
  types
* Module:Game/tags and Module:Game/gem tags
* Module:Item/config: item classes the item exporter exports but the config
  does not know
* Module:Modifier compatibility/config: mod domain and generation type numbers

Editing Module:Game makes the wiki rebuild nearly every page, so the aim is to
find every change before the first edit and make them all in one edit. The
wording for new entries still has to be chosen by hand, so this only reports;
it never edits the wiki.

Usage::

    pypoe_exporter poe2wiki game check -wr
    pypoe_exporter poe2wiki game check --sandbox -wr
    pypoe_exporter poe2wiki game check --module-dir path/to/saved/modules -p

Agreement
===============================================================================

See PyPoE/LICENSE
"""

# =============================================================================
# Imports
# =============================================================================

import os
import re
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from PyPoE.cli.core import Msg, console
from PyPoE.cli.exporter.poe2wiki.handler import WIKIS, ExporterHandler
from PyPoE.cli.exporter.poe2wiki.lua_reader import LuaRef, read_lua_module
from PyPoE.cli.exporter.poe2wiki.parser import BaseParser
from PyPoE.cli.exporter.util import get_content_path
from PyPoE.poe import poe2constants as constants
from PyPoE.poe.file.dat import DatFile

# =============================================================================
# Globals
# =============================================================================

__all__ = ["GameCheckHandler", "GameCheckParser", "Checklist"]

MISSING = "Missing"
RENUMBERED = "Renumbered"
CHANGED = "Changed"
STALE = "Stale"
CHECK = "Check"

_KIND_ORDER = (MISSING, RENUMBERED, CHANGED, STALE, CHECK)

_KIND_HELP = {
    MISSING: "in the game, not in the module",
    RENUMBERED: "in both, but the number in the module is not the game's",
    CHANGED: "in both, but a value differs",
    STALE: "in the module, no longer in the game or unused",
    CHECK: "may be fine; a person should look",
}

# How many example ids to list for a mod domain or generation type
_EXAMPLES = 3

# =============================================================================
# Functions
# =============================================================================


def _require_target(value) -> Optional[str]:
    """Return 'Module:X' from a LuaRef like require('Module:X')."""
    if isinstance(value, LuaRef):
        m = re.search(r"""(?:require|loadData)\s*\(\s*['"]([^'"]+)['"]""", value.text)
        if m:
            return m.group(1)
    return None


def _words(text: str) -> set:
    """Lower-case words of a label, an enum name or a CamelCase id."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).replace("_", " ").replace("'", "")
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _lua_str(text: str) -> str:
    return "'%s'" % text.replace("\\", "\\\\").replace("'", "\\'")


def _enum_name(enum, value) -> Optional[str]:
    try:
        return enum(value).name
    except ValueError:
        return None


def _title_to_file(title: str) -> str:
    return re.sub(r"[:/ ]", "_", title) + ".lua"


# =============================================================================
# Classes
# =============================================================================


class Checklist:
    """Findings grouped by section, written out as Markdown."""

    def __init__(self):
        self.sections: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self.notes: List[str] = []

    def section(self, name: str, module: str, where: str, source: str):
        self.sections[name] = {
            "module": module,
            "where": where,
            "source": source,
            "items": [],
            "lua": [],
        }

    def add(self, section: str, kind: str, text: str):
        self.sections[section]["items"].append((kind, text))

    def add_lua(self, section: str, text: str):
        self.sections[section]["lua"].append(text)

    def count(self, section=None, kind=None) -> int:
        n = 0
        for name, s in self.sections.items():
            if section is not None and name != section:
                continue
            n += sum(1 for k, _ in s["items"] if kind is None or k == kind)
        return n

    def to_markdown(self, header: List[str]) -> str:
        out = ["# Module:Game checklist", ""]
        out.extend(header)
        out.append("")
        for kind in _KIND_ORDER:
            out.append("* **%s**: %s" % (kind, _KIND_HELP[kind]))
        out.append("")

        modules = OrderedDict()
        for name, s in self.sections.items():
            modules.setdefault(s["module"], []).append(name)

        out.append("## Summary")
        out.append("")
        out.append("| Module | Section | " + " | ".join(_KIND_ORDER) + " |")
        out.append("|---|---|" + "---|" * len(_KIND_ORDER))
        for module, names in modules.items():
            for name in names:
                counts = [self.count(name, k) for k in _KIND_ORDER]
                cells = [str(c) if c else "" for c in counts]
                out.append("| %s | %s | %s |" % (module, name, " | ".join(cells)))
        out.append("")
        total = self.count()
        if total == 0:
            out.append("Nothing to update.")
            out.append("")

        for module, names in modules.items():
            if not any(self.sections[n]["items"] for n in names):
                continue
            out.append("## %s" % module)
            out.append("")
            for name in names:
                s = self.sections[name]
                if not s["items"]:
                    continue
                out.append("### %s" % name)
                out.append("")
                out.append("`%s`, from %s" % (s["where"], s["source"]))
                out.append("")
                for kind in _KIND_ORDER:
                    for k, text in s["items"]:
                        if k == kind:
                            out.append("- [ ] **%s** %s" % (k, text))
                out.append("")
                if s["lua"]:
                    out.append("Starting point for the new entries (check the wording):")
                    out.append("")
                    out.append("```lua")
                    out.extend(s["lua"])
                    out.append("```")
                    out.append("")

        if self.notes:
            out.append("## Notes")
            out.append("")
            for note in self.notes:
                out.append("* %s" % note)
            out.append("")

        return "\n".join(out)


class GameCheckHandler(ExporterHandler):
    def __init__(self, sub_parser):
        self.parser = sub_parser.add_parser(
            "game",
            help="Check the wiki's Module:Game and related modules against the game data",
        )
        self.parser.set_defaults(func=lambda args: self.parser.print_help())
        game_sub = self.parser.add_subparsers()

        parser = game_sub.add_parser(
            "check",
            help=(
                "List every entry of Module:Game, its tags submodules, Module:Item/config "
                "and Module:Modifier compatibility/config that is missing, renumbered or "
                "stale. Reads the wiki; never edits it."
            ),
        )
        self.add_default_parsers(
            parser=parser,
            cls=GameCheckParser,
            handler=GameCheckParser.handle_check,
            wiki=False,
        )
        parser.add_argument(
            "--sandbox",
            help="Check the /sandbox version of each module instead of the live one",
            action="store_true",
        )
        parser.add_argument(
            "--module-dir",
            dest="module_dir",
            help=(
                "Read the modules from .lua files in this folder instead of the wiki. "
                "File names are the page titles with ':', '/' and spaces replaced by '_', "
                "e.g. Module_Game.lua, Module_Game_tags.lua, Module_Item_config.lua"
            ),
        )
        parser.add_argument(
            "--wiki-url",
            dest="wiki_url",
            help="Wiki to read the modules from (default: %s)" % WIKIS["English"],
        )
        parser.add_argument(
            "--save-modules",
            dest="save_modules",
            action="store_true",
            help="Also save the modules read from the wiki to the output folder",
        )


class GameCheckParser(BaseParser):
    _files = [
        "ItemClasses.datc64",
        "ItemClassCategories.datc64",
        "BaseItemTypes.datc64",
        "Rarity.datc64",
        "Characters.datc64",
        "Ascendancy.datc64",
        "CostTypes.datc64",
        "MonsterCategories.datc64",
        "MicrotransactionCategory.datc64",
        "Tags.datc64",
        "GemTags.datc64",
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cl = Checklist()
        self.revisions: Dict[str, str] = OrderedDict()
        self._site = None
        self._sources: Dict[str, str] = {}

    # -------------------------------------------------------------------------
    # Entry point
    # -------------------------------------------------------------------------

    def handle_check(self, parsed_args, out_dir):
        self.parsed_args = parsed_args
        self.out_dir = out_dir
        sandbox = "/sandbox" if parsed_args.sandbox else ""

        game_title = "Module:Game" + sandbox
        game = self.read_module(game_title)
        if game is None:
            return 1

        tags_title = _require_target(game.get("game.constants.tags")) or "Module:Game/tags"
        gem_tags_title = _require_target(game.get("gem_tags")) or "Module:Game/gem tags"
        tags = self.read_module(tags_title)
        gem_tags = self.read_module(gem_tags_title)
        item_cfg = self.read_module("Module:Item/config" + sandbox)
        mc_cfg = self.read_module("Module:Modifier compatibility/config" + sandbox)

        console("Reading mods...")
        mods = self._read_raw("Mods.datc64")

        self.check_item_classes(game, game_title)
        self.check_mod_numbers(
            game,
            game_title,
            mods,
            "Mod domains",
            "game.constants.mod.domains",
            "Domain",
            constants.MOD_DOMAIN,
        )
        self.check_mod_numbers(
            game,
            game_title,
            mods,
            "Mod generation types",
            "game.constants.mod.generation_types",
            "GenerationType",
            constants.MOD_GENERATION_TYPE,
        )
        self.check_rarities(game, game_title)
        self.check_characters(game, game_title)
        self.check_ascendancies(game, game_title)
        self.check_cost_types(game, game_title)
        self.check_monster_categories(game, game_title)
        self.check_cosmetic_types(game, game_title)
        if tags is not None:
            self.check_tags(tags, tags_title)
        if gem_tags is not None:
            self.check_gem_tags(gem_tags, gem_tags_title)
        if item_cfg is not None:
            self.check_item_config(item_cfg, "Module:Item/config" + sandbox, game)
        if mc_cfg is not None:
            self.check_mod_compat_config(
                mc_cfg, "Module:Modifier compatibility/config" + sandbox, game, mods
            )

        if parsed_args.module_dir:
            self.cl.notes.append(
                "Category pages were not checked, because the modules were read from files."
            )
        else:
            self.check_categories(game, game_title, item_cfg)

        self.cl.notes.append(
            "Not checked: tables that do not come from numbered game data "
            "(units, leagues, attributes, damage types, influences, gem quality types, "
            "gem levels, NPC masters)."
        )

        text = self.cl.to_markdown(self._header())

        console(
            "%s findings: %s"
            % (
                self.cl.count(),
                ", ".join("%s %s" % (self.cl.count(kind=k), k.lower()) for k in _KIND_ORDER),
            )
        )
        if parsed_args.print or not parsed_args.write:
            console(text)
        if parsed_args.write:
            path = os.path.join(out_dir, "module_game_checklist.md")
            console('Writing checklist to "%s"...' % path)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        console("Done.")
        return 0

    def _header(self) -> List[str]:
        lines = ["Generated %s." % datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")]
        try:
            lines.append("Game data: `%s`." % get_content_path(2))
        except Exception:
            pass
        lines.append("")
        lines.append("Modules read:")
        lines.append("")
        for title, rev in self.revisions.items():
            lines.append("* %s (%s)" % (title, rev))
        return lines

    # -------------------------------------------------------------------------
    # Reading
    # -------------------------------------------------------------------------

    def _read_raw(self, file_name):
        """Read a dat file without resolving enums, so unknown numbers are kept."""
        df = DatFile(file_name, specification=self.specification)
        df.read(
            file_path_or_raw=self.file_system.get_file("Data/Balance/" + file_name),
            use_dat_value=False,
            x64=True,
        )
        return df.reader

    def read_module(self, title: str) -> Optional[Dict[str, Any]]:
        text = None
        if self.parsed_args.module_dir:
            path = os.path.join(self.parsed_args.module_dir, _title_to_file(title))
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                self.revisions[title] = "file %s" % path
            else:
                console('"%s" not found, skipping %s' % (path, title), msg=Msg.warning)
                return None
        else:
            text = self._fetch(title)
            if text is None:
                return None
            if self.parsed_args.save_modules:
                with open(
                    os.path.join(self.out_dir, _title_to_file(title)), "w", encoding="utf-8"
                ) as f:
                    f.write(text)
        self._sources[title] = text
        try:
            return read_lua_module(text)
        except ValueError as e:
            console("Could not read %s: %s" % (title, e), msg=Msg.error)
            return None

    def _connect(self):
        """Connect to the wiki anonymously (read only)."""
        import mwclient

        if self._site is None:
            url = self.parsed_args.wiki_url or WIKIS["English"]
            console("Reading from %s..." % url)
            self._site = mwclient.Site(
                url, path="/", scheme="https", clients_useragent="PyPoE Module:Game check"
            )

    def _fetch(self, title: str) -> Optional[str]:
        self._connect()
        page = self._site.pages[title]
        if not page.exists:
            console("%s does not exist on the wiki, skipping it" % title, msg=Msg.warning)
            return None
        text = page.text()
        rev = next(page.revisions(limit=1, prop="ids|timestamp|user"), None)
        if rev:
            self.revisions[title] = "revision %s, %s by %s" % (
                rev["revid"],
                datetime(*rev["timestamp"][:6]).strftime("%Y-%m-%d %H:%M UTC"),
                rev.get("user", "?"),
            )
        else:
            self.revisions[title] = "current revision"
        return text

    # -------------------------------------------------------------------------
    # Module:Game
    # -------------------------------------------------------------------------

    def _table(self, module: Dict[str, Any], path: str, section: str) -> Dict[Any, Any]:
        table = module.get(path)
        if not isinstance(table, dict):
            self.cl.add(section, MISSING, "the table `%s` itself" % path)
            return {}
        return table

    def check_item_classes(self, game, title):
        sec = "Item classes"
        path = "game.constants.item.classes"
        self.cl.section(sec, title, path, "ItemClasses.dat (id = row + 1)")
        table = self._table(game, path, sec)

        bases = Counter()
        for row in self.rr["BaseItemTypes.datc64"]:
            if row["ItemClass"] is not None:
                bases[row["ItemClass"]["Id"]] += 1

        by_number = {v.get("id"): k for k, v in table.items() if isinstance(v, dict)}
        flags = (
            ("can_be_corrupted", "CanBeCorrupted"),
            ("can_be_double_corrupted", "CanBeDoubleCorrupted"),
            ("can_have_influences", "CanHaveInfluence"),
        )
        seen = set()
        flag_diffs = []
        for row in self.rr["ItemClasses.datc64"]:
            cid = row["Id"]
            number = row.rowid + 1
            seen.add(cid)
            used = "%s base items" % bases[cid] if bases[cid] else "no base items"
            entry = table.get(cid)
            if entry is None:
                other = by_number.get(number)
                if other is not None:
                    self.cl.add(
                        sec,
                        MISSING,
                        '`%s` = %s, game name "%s", %s. The module has `%s` at %s '
                        "(renamed, or moved up by an insert?)"
                        % (cid, number, row["Name"], used, other, number),
                    )
                else:
                    self.cl.add(
                        sec,
                        MISSING,
                        '`%s` = %s, game name "%s", %s' % (cid, number, row["Name"], used),
                    )
                self.cl.add_lua(sec, self._item_class_lua(row, number))
                continue
            if entry.get("id") != number:
                self.cl.add(
                    sec,
                    RENUMBERED,
                    "`%s`: module id %s, game %s" % (cid, entry.get("id"), number),
                )
            if entry.get("disabled"):
                continue
            if row["Name"] and entry.get("name") != row["Name"]:
                self.cl.add(
                    sec,
                    CHANGED,
                    '`%s` name: module "%s", game "%s"' % (cid, entry.get("name"), row["Name"]),
                )
            for key, column in flags:
                if (
                    key in entry
                    and column in row.parent.table_columns
                    and bool(entry[key]) != bool(row[column])
                ):
                    flag_diffs.append(
                        "`%s` %s (module %s, game %s)"
                        % (cid, key, str(entry[key]).lower(), str(bool(row[column])).lower())
                    )
        if flag_diffs:
            # These flags in ItemClasses.dat do not match what the game does (in 1.0, tablets
            # can be corrupted and talismans and jewels double corrupted, although the game
            # data says no), so they are listed for reference only.
            self.cl.notes.append(
                "Corruption and influence flags that differ from ItemClasses.dat. The game data "
                "is not reliable for these, so check in game before changing any: "
                + ", ".join(flag_diffs)
                + "."
            )
        for key, entry in table.items():
            if key not in seen:
                self.cl.add(
                    sec,
                    STALE,
                    "`%s` (id %s) is not in ItemClasses.dat"
                    % (key, entry.get("id") if isinstance(entry, dict) else "?"),
                )

    def _item_class_lua(self, row, number) -> str:
        name = row["Name"] or ""
        single = name[:-1] if name.endswith("s") else name
        lines = [
            "    [%s] = {" % _lua_str(row["Id"]),
            "        id = %s," % number,
            "        name = %s," % _lua_str(name),
        ]
        if name:
            lines += [
                "        full = %s," % _lua_str(single),
                "        long_upper = %s," % _lua_str(single),
                "        long_lower = %s," % _lua_str(single.lower()),
                "        long_upper_plural = %s," % _lua_str(name),
                "        long_lower_plural = %s," % _lua_str(name.lower()),
                "        cats = {%s}," % _lua_str(name.lower()),
            ]
        keys = row.parent.table_columns
        for key, column in (
            ("can_be_corrupted", "CanBeCorrupted"),
            ("can_be_double_corrupted", "CanBeDoubleCorrupted"),
            ("can_have_influences", "CanHaveInfluence"),
        ):
            if column in keys:
                lines.append("        %s = %s," % (key, str(bool(row[column])).lower()))
        if not name:
            lines.append("        disabled = true,")
        lines.append("    },")
        return "\n".join(lines)

    def check_mod_numbers(self, game, title, mods, sec, path, column, enum):
        self.cl.section(sec, title, path, "Mods.dat %s and PyPoE's %s" % (column, enum.__name__))
        table = self._table(game, path, sec)

        used = Counter()
        examples = defaultdict(list)
        for row in mods:
            value = row[column]
            used[value] += 1
            if len(examples[value]) < _EXAMPLES:
                examples[value].append(row["Id"])

        def describe(n):
            if not used[n]:
                return "no mods"
            return "%s mods, e.g. %s" % (used[n], ", ".join("`%s`" % i for i in examples[n]))

        for n in sorted(used):
            entry = table.get(n)
            name = _enum_name(enum, n)
            if entry is None:
                self.cl.add(
                    sec,
                    MISSING,
                    "%s (PyPoE: %s): %s" % (n, name or "not in PyPoE yet", describe(n)),
                )
                guess = (name or "TODO").replace("_", " ").capitalize()
                self.cl.add_lua(
                    sec,
                    "    [%s] = {\n        short_upper = %s,\n        short_lower = %s,\n    },"
                    % (n, _lua_str(guess), _lua_str(guess.lower())),
                )
            if name is None:
                self.cl.add(
                    sec,
                    CHECK,
                    "%s is used by the game but missing from PyPoE's %s" % (n, enum.__name__),
                )

        for n, entry in table.items():
            if not isinstance(entry, dict):
                continue
            label = entry.get("short_upper", "")
            name = _enum_name(enum, n)
            if not used[n]:
                self.cl.add(
                    sec,
                    STALE,
                    '%s "%s": no mods use it (PyPoE: %s)' % (n, label, name or "unused"),
                )
            elif name and not (_words(label) & _words(name.replace("_", " "))):
                self.cl.add(
                    sec,
                    CHECK,
                    '%s "%s" does not share a word with PyPoE\'s %s: %s'
                    % (n, label, name, describe(n)),
                )

        # The same label twice usually means an entry was left behind after a renumbering
        labels = defaultdict(list)
        for n, entry in table.items():
            if isinstance(entry, dict) and entry.get("short_upper"):
                labels[entry["short_upper"]].append(n)
        for label, numbers in labels.items():
            if len(numbers) > 1:
                self.cl.add(
                    sec,
                    CHECK,
                    '"%s" is used for %s' % (label, " and ".join(str(n) for n in numbers)),
                )

    def check_rarities(self, game, title):
        sec = "Rarities"
        path = "game.constants.rarities"
        self.cl.section(sec, title, path, "Rarity.dat (id = row + 1)")
        table = self._table(game, path, sec)
        order = game.get("game.constants.rarity_order") or {}
        order = set(order.values()) if isinstance(order, dict) else set()
        seen = set()
        for row in self.rr["Rarity.datc64"]:
            key = row["Id"].lower()
            seen.add(key)
            entry = table.get(key)
            if entry is None:
                # Only rarities an item can have matter here
                self.cl.add(sec, CHECK, "`%s` (row %s) is not in the module" % (key, row.rowid))
                continue
            if entry.get("id") != row.rowid + 1:
                self.cl.add(
                    sec,
                    RENUMBERED,
                    "`%s`: module id %s, game %s" % (key, entry.get("id"), row.rowid + 1),
                )
            if order and key not in order:
                self.cl.add(sec, CHANGED, "`%s` is not in rarity_order" % key)
        for key in table:
            if key not in seen:
                self.cl.add(sec, STALE, "`%s` is not in Rarity.dat" % key)

    def check_characters(self, game, title):
        sec = "Characters"
        path = "game.constants.characters"
        self.cl.section(sec, title, path, "Characters.dat (id = row)")
        table = self._table(game, path, sec)
        order = game.get("game.constants.characters_order") or {}
        order = list(order.values()) if isinstance(order, dict) else []
        seen = set()
        for row in self.rr["Characters.datc64"]:
            name = row["Name"]
            seen.add(name)
            entry = table.get(name)
            if not isinstance(entry, dict):
                self.cl.add(
                    sec,
                    MISSING,
                    "`%s` (%s) = %s, str %s, dex %s, int %s"
                    % (
                        name,
                        row["Id"],
                        row.rowid,
                        row["BaseStrength"],
                        row["BaseDexterity"],
                        row["BaseIntelligence"],
                    ),
                )
                continue
            if entry.get("id") != row.rowid:
                self.cl.add(
                    sec,
                    RENUMBERED,
                    "`%s`: module id %s, game %s" % (name, entry.get("id"), row.rowid),
                )
            for key, column in (
                ("str", "BaseStrength"),
                ("dex", "BaseDexterity"),
                ("int", "BaseIntelligence"),
            ):
                if key in entry and entry[key] != row[column]:
                    self.cl.add(
                        sec,
                        CHANGED,
                        "`%s` %s: module %s, game %s" % (name, key, entry[key], row[column]),
                    )
            if order and name not in order:
                self.cl.add(sec, CHANGED, "`%s` is not in characters_order" % name)
        for key, entry in table.items():
            if isinstance(entry, dict) and "id" in entry and key not in seen:
                self.cl.add(sec, STALE, "`%s` is not in Characters.dat" % key)

    def check_ascendancies(self, game, title):
        sec = "Ascendancies"
        path = "game.constants.ascendancy"
        self.cl.section(
            sec, title, path, "Ascendancy.dat (id = row + 1, character = Characters row)"
        )
        table = self._table(game, path, sec)
        seen = set()
        for row in self.rr["Ascendancy.datc64"]:
            aid = row["Id"]
            seen.add(aid)
            number = row.rowid + 1
            character = row["Character"].rowid if row["Character"] is not None else None
            entry = table.get(aid)
            if entry is None:
                self.cl.add(
                    sec,
                    MISSING,
                    '`%s` = %s, "%s", character %s' % (aid, number, row["Name"], character),
                )
                self.cl.add_lua(
                    sec,
                    "    [%s] = {\n        id = %s,\n        character = %s,\n"
                    "        name = %s,\n    },"
                    % (_lua_str(aid), number, character, _lua_str(row["Name"] or "")),
                )
                continue
            if entry.get("id") != number:
                self.cl.add(
                    sec, RENUMBERED, "`%s`: module id %s, game %s" % (aid, entry.get("id"), number)
                )
            if entry.get("character") != character:
                self.cl.add(
                    sec,
                    CHANGED,
                    "`%s` character: module %s, game %s" % (aid, entry.get("character"), character),
                )
            if entry.get("name") != row["Name"]:
                self.cl.add(
                    sec,
                    CHANGED,
                    '`%s` name: module "%s", game "%s"' % (aid, entry.get("name"), row["Name"]),
                )
        for key in table:
            if key not in seen:
                self.cl.add(sec, STALE, "`%s` is not in Ascendancy.dat" % key)

    def _check_ids(self, sec, table, ids: Iterable[str], source):
        ids = list(ids)
        for i in ids:
            if i not in table:
                self.cl.add(sec, MISSING, "`%s`" % i)
        for key in table:
            if key not in ids:
                self.cl.add(sec, STALE, "`%s` is not in %s" % (key, source))

    def check_cost_types(self, game, title):
        sec = "Cost types"
        path = "game.constants.skill.cost_types"
        self.cl.section(sec, title, path, "CostTypes.dat")
        table = self._table(game, path, sec)
        self._check_ids(sec, table, (r["Id"] for r in self.rr["CostTypes.datc64"]), "CostTypes.dat")

    def check_monster_categories(self, game, title):
        sec = "Monster categories"
        path = "game.constants.monster.categories"
        self.cl.section(sec, title, path, "MonsterCategories.dat (id = row + 1)")
        table = self._table(game, path, sec)
        seen = set()
        for row in self.rr["MonsterCategories.datc64"]:
            name = row["Name"]
            seen.add(name)
            entry = table.get(name)
            if entry is None:
                self.cl.add(sec, MISSING, "`%s` = %s" % (name, row.rowid + 1))
            elif entry.get("id") != row.rowid + 1:
                self.cl.add(
                    sec,
                    RENUMBERED,
                    "`%s`: module id %s, game %s" % (name, entry.get("id"), row.rowid + 1),
                )
        for key in table:
            if key not in seen:
                self.cl.add(sec, STALE, "`%s` is not in MonsterCategories.dat" % key)

    def check_cosmetic_types(self, game, title):
        sec = "Cosmetic item types"
        path = "game.constants.item.cosmetic_item_types"
        self.cl.section(sec, title, path, "MicrotransactionCategory.dat names")
        table = self._table(game, path, sec)
        names = [r["Name"] for r in self.rr["MicrotransactionCategory.datc64"] if r["Name"]]
        self._check_ids(sec, table, names, "MicrotransactionCategory.dat")

    # -------------------------------------------------------------------------
    # Category pages
    # -------------------------------------------------------------------------

    @staticmethod
    def _category_names(game, item_cfg) -> "OrderedDict[str, Any]":
        """
        The categories Module:Item puts item pages in, from the module tables.

        Returns a dict of category name to (kind, where it comes from). A class's
        "Unique ..." category is only used once a unique of that class is on the wiki,
        so those are CHECK rather than MISSING.
        """
        found: "OrderedDict[str, Any]" = OrderedDict()

        def add(name, kind, where):
            if isinstance(name, str) and name and "%" not in name and name not in found:
                found[name] = (kind, where)

        def values(table):
            if isinstance(table, dict):
                return [table[k] for k in sorted(k for k in table if isinstance(k, int))]
            return []

        classes = game.get("game.constants.item.classes")
        if isinstance(classes, dict):
            for cid, entry in classes.items():
                if not isinstance(entry, dict) or entry.get("disabled"):
                    continue
                cats = values(entry.get("cats"))
                if not cats:
                    # Module:Item falls back to the class name
                    add(entry.get("name"), MISSING, "item class `%s`" % cid)
                for cat in cats:
                    add(cat, MISSING, "item class `%s`" % cid)
                for cat in cats:
                    if isinstance(cat, str):
                        add(
                            "Unique " + cat,
                            CHECK,
                            "item class `%s`, used once a unique of it is on the wiki" % cid,
                        )
        cosmetics = game.get("game.constants.item.cosmetic_item_types")
        if isinstance(cosmetics, dict):
            for key, entry in cosmetics.items():
                if isinstance(entry, dict):
                    for cat in values(entry.get("cats")):
                        add(cat, MISSING, "cosmetic type `%s`" % key)
        if item_cfg is not None:
            i18n = item_cfg.get("cfg.i18n.categories")
            if isinstance(i18n, dict):
                for key, cat in i18n.items():
                    add(cat, MISSING, "Module:Item/config `cfg.i18n.categories.%s`" % key)
            tags = item_cfg.get("cfg.acquisition_tags")
            if isinstance(tags, dict):
                for key, entry in tags.items():
                    if isinstance(entry, dict):
                        add(entry.get("cat"), MISSING, "acquisition tag `%s`" % key)
        return found

    def _missing_pages(self, titles: List[str]) -> List[str]:
        """The titles of the pages that do not exist, read anonymously from the wiki."""
        self._connect()
        missing = []
        for i in range(0, len(titles), 50):
            batch = titles[i : i + 50]
            # The wiki answers POST requests (the default of api()) with its help page
            result = self._site.get("query", titles="|".join(batch))["query"]
            # The API gives back normalised titles (first letter in upper case)
            back = {n["to"]: n["from"] for n in result.get("normalized", [])}
            for page in result.get("pages", {}).values():
                if "missing" in page or "invalid" in page:
                    title = page.get("title", "")
                    missing.append(back.get(title, title))
        return missing

    def check_categories(self, game, game_title, item_cfg):
        sec = "Category pages"
        self.cl.section(
            sec,
            "Category pages",
            "Category:",
            "the categories %s and Module:Item/config give item pages" % game_title,
        )
        found = self._category_names(game, item_cfg)
        console("Checking %s category pages..." % len(found))
        titles = {"Category:" + name: name for name in found}
        try:
            missing = set(self._missing_pages(list(titles)))
        except Exception as e:
            console("Could not check category pages: %s" % e, msg=Msg.warning)
            self.cl.notes.append("Category pages could not be checked: %s" % e)
            return
        for title, name in titles.items():
            if title in missing:
                kind, where = found[name]
                self.cl.add(
                    sec,
                    kind,
                    "`Category:%s` does not exist (%s)" % (name[:1].upper() + name[1:], where),
                )
        self.cl.notes.append(
            "Not checked for category pages: gem categories by attribute and gem tag "
            "(e.g. Category:Strength skill gems), which depend on which gems exist."
        )

    # -------------------------------------------------------------------------
    # Tags submodules
    # -------------------------------------------------------------------------

    def check_tags(self, tags_module, title):
        sec = "Tags"
        self.cl.section(sec, title, "return", "Tags.dat (rebuilt by `poe2wiki lua tags`)")
        table = tags_module.get("return")
        if isinstance(table, LuaRef):
            table = tags_module.get(table.text)
        if not isinstance(table, dict):
            self.cl.add(sec, CHECK, "could not read the table this module returns")
            return
        seen = set()
        for row in self.rr["Tags.datc64"]:
            tid = row["Id"]
            seen.add(tid)
            entry = table.get(tid)
            if entry is None:
                self.cl.add(sec, MISSING, "`%s`" % tid)
            elif (entry.get("name") or "") != (row["DisplayString"] or ""):
                self.cl.add(
                    sec,
                    CHANGED,
                    '`%s` name: module "%s", game "%s"'
                    % (tid, entry.get("name") or "", row["DisplayString"] or ""),
                )
        for key in table:
            if key not in seen:
                self.cl.add(sec, STALE, "`%s` is not in Tags.dat" % key)

    def check_gem_tags(self, gem_module, title):
        sec = "Gem tags"
        self.cl.section(sec, title, "tags", "GemTags.dat (id = row + 1)")
        ret = gem_module.get("return")
        table = None
        if isinstance(ret, LuaRef):
            table = gem_module.get(ret.text + ".tags")
            ret = gem_module.get(ret.text)
        if table is None and isinstance(ret, dict):
            table = ret.get("tags")
            if isinstance(table, LuaRef):
                table = gem_module.get(table.text)
        if not isinstance(table, dict):
            self.cl.add(sec, CHECK, "could not read the tags table of this module")
            return
        seen = set()
        for row in self.rr["GemTags.datc64"]:
            gid = row["Id"]
            seen.add(gid)
            entry = table.get(gid)
            if entry is None:
                self.cl.add(sec, MISSING, "`%s` = %s" % (gid, row.rowid + 1))
            elif entry.get("id") != row.rowid + 1:
                self.cl.add(
                    sec,
                    RENUMBERED,
                    "`%s`: module id %s, game %s" % (gid, entry.get("id"), row.rowid + 1),
                )
        for key in table:
            if key not in seen:
                self.cl.add(sec, STALE, "`%s` is not in GemTags.dat" % key)

    # -------------------------------------------------------------------------
    # Module:Item/config
    # -------------------------------------------------------------------------

    @staticmethod
    def _class_locations(cfg: Dict[str, Any]) -> Dict[str, List[str]]:
        """Map each string key or list value in the config to where it appears."""
        found = defaultdict(list)

        def walk(value, path):
            if not isinstance(value, dict):
                return
            for k, v in value.items():
                sub = "%s.%s" % (path, k) if isinstance(k, str) else "%s[%s]" % (path, k)
                if isinstance(k, str):
                    found[k].append(path)
                if isinstance(v, str) and isinstance(k, int):
                    found[v].append(path)
                walk(v, sub)

        for name, value in cfg.items():
            walk(value, name)
        return found

    def check_item_config(self, cfg, title, game):
        sec = "Item classes in Module:Item/config"
        self.cl.section(
            sec,
            title,
            "cfg.*",
            "the item exporter's class list; suggestions copy a class the exporter treats the same",
        )
        try:
            from PyPoE.cli.exporter.poe2wiki.parsers.item import ItemsParser
        except Exception as e:
            self.cl.add(sec, CHECK, "could not load the item exporter: %s" % e)
            return

        cls_map = ItemsParser._cls_map
        excluded = set(getattr(ItemsParser, "_EXCLUDE_CLASSES", ()))
        bases = Counter()
        for row in self.rr["BaseItemTypes.datc64"]:
            if row["ItemClass"] is not None:
                bases[row["ItemClass"]["Id"]] += 1
        category = {}
        for row in self.rr["ItemClasses.datc64"]:
            cat = row["ItemClassCategory"]
            category[row["Id"]] = cat["Id"] if cat is not None else None
        game_classes = set(category)

        for cid in sorted(game_classes):
            if bases[cid] and cid not in cls_map and cid not in excluded:
                self.cl.add(
                    sec,
                    CHECK,
                    "`%s` has %s base items, but the item exporter neither exports nor skips "
                    "it yet (add it to `ItemsParser._cls_map` or `_EXCLUDE_CLASSES`)"
                    % (cid, bases[cid]),
                )

        where = self._class_locations(cfg)
        game_table = game.get("game.constants.item.classes") or {}

        for cid in cls_map:
            if cid in excluded or not bases[cid]:
                continue
            if cid not in game_classes:
                self.cl.add(
                    sec,
                    CHECK,
                    "the item exporter knows `%s`, which is not in ItemClasses.dat" % cid,
                )
                continue
            if cid not in game_table:
                note = " It is also missing from Module:Game."
            else:
                note = ""
            twins = [
                c
                for c, funcs in cls_map.items()
                if c != cid and c not in excluded and funcs == cls_map[cid] and c in where
            ]
            if not twins:
                twins = [
                    c
                    for c, cat in category.items()
                    if c != cid and cat is not None and cat == category[cid] and c in where
                ]
            mine = set(where.get(cid, ()))
            todo = OrderedDict()
            for twin in twins:
                for loc in where[twin]:
                    if loc not in mine:
                        todo.setdefault(loc, []).append(twin)
            # Only suggest places that most of the similar classes share; a place
            # that only one or two of them use is that class's own business
            todo = OrderedDict(
                (loc, ts) for loc, ts in todo.items() if len(set(ts)) * 2 > len(twins)
            )
            if not twins and not mine and cls_map[cid]:
                self.cl.add(
                    sec,
                    CHECK,
                    "`%s` (%s base items) appears nowhere in the config, and no class the "
                    "exporter treats the same does either.%s" % (cid, bases[cid], note),
                )
            elif todo:
                self.cl.add(
                    sec,
                    MISSING,
                    "`%s` (%s base items): add to %s.%s"
                    % (
                        cid,
                        bases[cid],
                        "; ".join(
                            "`%s` (like %s)" % (loc, ", ".join("`%s`" % t for t in ts))
                            for loc, ts in todo.items()
                        ),
                        note,
                    ),
                )

        # Keys of class tables that are not item classes any more
        for path in ("cfg.i18n.item_class_map", "cfg.class_specifics"):
            table = cfg.get(path)
            if isinstance(table, dict):
                for key in table:
                    if isinstance(key, str) and key not in game_classes:
                        self.cl.add(
                            sec, STALE, "`%s` in `%s` is not in ItemClasses.dat" % (key, path)
                        )
        groups = cfg.get("cfg.class_groups")
        if isinstance(groups, dict):
            for gname, group in groups.items():
                keys = group.get("keys") if isinstance(group, dict) else None
                if isinstance(keys, dict):
                    for key in keys:
                        if key not in game_classes:
                            self.cl.add(
                                sec,
                                STALE,
                                "`%s` in `cfg.class_groups.%s.keys` is not in ItemClasses.dat"
                                % (key, gname),
                            )

    # -------------------------------------------------------------------------
    # Module:Modifier compatibility/config
    # -------------------------------------------------------------------------

    def check_mod_compat_config(self, cfg, title, game, mods):
        sec = "Numbers in Module:Modifier compatibility/config"
        self.cl.section(sec, title, "cfg.mod_domains*, cfg.mod_generation_types", "Mods.dat")
        domains = Counter(row["Domain"] for row in mods)
        gen_types = Counter(row["GenerationType"] for row in mods)
        game_classes = {row["Id"] for row in self.rr["ItemClasses.datc64"]}
        by_class = cfg.get("cfg.mod_domains_by_item_class")
        if isinstance(by_class, dict):
            for cid, n in by_class.items():
                if cid not in game_classes:
                    self.cl.add(sec, STALE, "`%s` (domain %s) is not in ItemClasses.dat" % (cid, n))
                if not domains[n]:
                    self.cl.add(
                        sec,
                        RENUMBERED,
                        "`%s` = %s, but no mods use domain %s (PyPoE: %s)"
                        % (cid, n, n, _enum_name(constants.MOD_DOMAIN, n) or "unused"),
                    )

        for path, enum, used in (
            ("cfg.mod_domains", constants.MOD_DOMAIN, domains),
            ("cfg.mod_generation_types", constants.MOD_GENERATION_TYPE, gen_types),
        ):
            table = cfg.get(path)
            if not isinstance(table, dict):
                continue
            for key, n in table.items():
                name = _enum_name(enum, n)
                if not used[n]:
                    self.cl.add(
                        sec,
                        RENUMBERED,
                        "`%s.%s` = %s, but no mods use it (PyPoE: %s)" % (path, key, n, name),
                    )
                elif name is None or not (_words(str(key)) & _words(name.replace("_", " "))):
                    self.cl.add(
                        sec,
                        CHECK,
                        "`%s.%s` = %s, which PyPoE calls %s" % (path, key, n, name),
                    )
