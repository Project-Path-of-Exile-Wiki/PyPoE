"""
Tests for the Module:Game checklist (pypoe_exporter poe2wiki game check)

They use small hand-written modules and fake .dat rows, so they need neither
the game files nor the wiki.
"""

from types import SimpleNamespace

from PyPoE.cli.exporter.poe2wiki.lua_reader import LuaRef, read_lua_module
from PyPoE.cli.exporter.poe2wiki.parsers import game as game_check

# =============================================================================
# Lua reader
# =============================================================================


def test_read_lua_module_tables():
    data = read_lua_module(
        """
local m_util = require('Module:Util')
local game = {}
-- a comment
--[[ a long
comment ]]
game.constants = {}
game.constants.mod = {}
game.constants.mod.domains = {
    [1] = {
        short_upper = 'Item',
        short_lower = "item",
    },
    [7] = nil, -- unused
    [40] = {
        short_upper = "Prospero's Coin",
    },
}
game.constants.order = {'a', 'b'; 'c'}
game.constants.size = 39 * 2
game.constants.tags = require('Module:Game/tags')
for k, v in pairs(game.constants) do
    if v then
        game.x = function() end
    end
end
return game
"""
    )
    domains = data["game.constants.mod.domains"]
    assert domains[1] == {"short_upper": "Item", "short_lower": "item"}
    assert 7 in domains and domains[7] is None
    assert domains[40]["short_upper"] == "Prospero's Coin"
    assert data["game.constants.order"] == {1: "a", 2: "b", 3: "c"}
    assert isinstance(data["game.constants.size"], LuaRef)
    assert game_check._require_target(data["game.constants.tags"]) == "Module:Game/tags"
    assert "game.x" not in data
    assert data["return"] == LuaRef("game")


def test_read_lua_module_values():
    data = read_lua_module(
        "local d = {a = true, b = false, c = -3, d = 0x10, e = 1.5, f = 'x\\'y\\n', "
        "g = [[long]], ['h i'] = {}}\nreturn d"
    )
    assert data["d"] == {
        "a": True,
        "b": False,
        "c": -3,
        "d": 16,
        "e": 1.5,
        "f": "x'y\n",
        "g": "long",
        "h i": {},
    }


# =============================================================================
# Checks
# =============================================================================


class FakeRow(dict):
    def __init__(self, rowid, columns, **values):
        super().__init__(values)
        self.rowid = rowid
        self.parent = SimpleNamespace(table_columns=columns)


def rows(*items):
    columns = set()
    for item in items:
        columns.update(item)
    return [FakeRow(i, columns, **item) for i, item in enumerate(items)]


def make_parser(rr):
    parser = object.__new__(game_check.GameCheckParser)
    parser.rr = rr
    parser.cl = game_check.Checklist()
    parser.revisions = {}
    return parser


def kinds(parser, section):
    return [(k, t) for k, t in parser.cl.sections[section]["items"]]


GAME = read_lua_module(
    """
local game = {}
game.constants = {}
game.constants.item = {}
game.constants.item.classes = {
    ['LifeFlask'] = { id = 1, name = 'Life Flasks', can_be_corrupted = true },
    ['Shield'] = { id = 2, name = 'Shields', can_be_corrupted = true },
    ['OldThing'] = { id = 3, name = 'Old Things' },
}
game.constants.mod = {}
game.constants.mod.domains = {
    [1] = { short_upper = 'Item', short_lower = 'item' },
    [2] = { short_upper = 'Flask', short_lower = 'flask' },
    [32] = { short_upper = 'Memory', short_lower = 'memory' },
    [34] = { short_upper = 'Memory', short_lower = 'memory' },
}
return game
"""
)


def test_item_classes():
    parser = make_parser(
        {
            "ItemClasses.datc64": rows(
                {"Id": "LifeFlask", "Name": "Life Flasks", "CanBeCorrupted": False},
                {"Id": "TowerShield", "Name": "Tower Shields", "CanBeCorrupted": False},
                {"Id": "Shield", "Name": "Shields", "CanBeCorrupted": True},
            ),
            "BaseItemTypes.datc64": [
                {"ItemClass": {"Id": "TowerShield"}},
                {"ItemClass": {"Id": "TowerShield"}},
            ],
        }
    )
    parser.check_item_classes(GAME, "Module:Game")
    found = kinds(parser, "Item classes")
    assert (
        game_check.MISSING,
        '`TowerShield` = 2, game name "Tower Shields", 2 base items. The module has `Shield` '
        "at 2 (renamed, or moved up by an insert?)",
    ) in found
    assert (game_check.RENUMBERED, "`Shield`: module id 2, game 3") in found
    # Flag differences are only a note, because the game data is wrong for some classes
    assert not [k for k, _ in found if k == game_check.CHANGED]
    assert any(
        "`LifeFlask` can_be_corrupted (module true, game false)" in n for n in parser.cl.notes
    )
    assert (game_check.STALE, "`OldThing` (id 3) is not in ItemClasses.dat") in found
    lua = parser.cl.sections["Item classes"]["lua"][0]
    assert "['TowerShield'] = {" in lua
    assert "full = 'Tower Shield'," in lua
    assert "can_be_corrupted = false," in lua


def test_mod_domains():
    mods = rows(
        {"Id": "ModA", "Domain": 1, "GenerationType": 1},
        {"Id": "ModB", "Domain": 34, "GenerationType": 1},
        {"Id": "ModC", "Domain": 41, "GenerationType": 1},
    )
    parser = make_parser({})
    parser.check_mod_numbers(
        GAME,
        "Module:Game",
        mods,
        "Mod domains",
        "game.constants.mod.domains",
        "Domain",
        game_check.constants.MOD_DOMAIN,
    )
    found = kinds(parser, "Mod domains")
    texts = "\n".join("%s %s" % f for f in found)
    assert "Missing 41 (PyPoE: not in PyPoE yet): 1 mods, e.g. `ModC`" in texts
    assert 'Stale 2 "Flask": no mods use it' in texts
    assert 'Stale 32 "Memory": no mods use it' in texts
    assert 'Check "Memory" is used for 32 and 34' in texts
    assert "[41] = {" in parser.cl.sections["Mod domains"]["lua"][0]


def test_markdown():
    parser = make_parser({})
    parser.cl.section("Things", "Module:Game", "game.things", "Things.dat")
    parser.cl.add("Things", game_check.MISSING, "`New`")
    text = parser.cl.to_markdown(["Header"])
    assert "| Module:Game | Things | 1 |" in text
    assert "- [ ] **Missing** `New`" in text


def test_item_config(monkeypatch):
    from PyPoE.cli.exporter.poe2wiki.parsers import item

    def armour():
        pass

    def shield():
        pass

    monkeypatch.setattr(
        item.ItemsParser,
        "_cls_map",
        {
            "Gloves": (armour,),
            "Boots": (armour,),
            "Focus": (armour,),
            "Shield": (armour, shield),
            "Buckler": (armour, shield),
            "TowerShield": (armour, shield),
        },
    )
    monkeypatch.setattr(item.ItemsParser, "_EXCLUDE_CLASSES", set())
    classes = ["Gloves", "Boots", "Focus", "Shield", "Buckler", "TowerShield"]
    parser = make_parser(
        {
            "ItemClasses.datc64": rows(*({"Id": c, "ItemClassCategory": None} for c in classes)),
            "BaseItemTypes.datc64": [{"ItemClass": {"Id": c}} for c in classes],
        }
    )
    cfg = read_lua_module(
        """
local cfg = {}
cfg.i18n = {}
cfg.i18n.item_class_map = { ['Focus'] = 'Focus', ['Shield'] = 'Shield', ['Buckler'] = 'Buckler' }
cfg.class_groups = {
    armor = { keys = { ['Gloves'] = true, ['Boots'] = true, ['Focus'] = true,
                       ['Shield'] = true, ['Buckler'] = true } },
}
cfg.class_specifics = { ['Shield'] = { args = {'block'} }, ['Buckler'] = { args = {'block'} } }
return cfg
"""
    )
    parser.check_item_config(cfg, "Module:Item/config", {})
    found = kinds(parser, "Item classes in Module:Item/config")
    # Only Focus of Gloves' look-alikes is in item_class_map, so Gloves is not flagged
    assert [t for _, t in found if t.startswith("`Gloves`")] == []
    (tower,) = [t for _, t in found if t.startswith("`TowerShield`")]
    assert "`cfg.i18n.item_class_map`" in tower
    assert "`cfg.class_groups.armor.keys`" in tower
    assert "`cfg.class_specifics`" in tower


def test_categories():
    game = read_lua_module(
        """
local game = {}
game.constants = {}
game.constants.item = {}
game.constants.item.classes = {
    ['Targe'] = { id = 1, name = 'Targes', cats = {'targes'} },
    ['Thing'] = { id = 2, name = 'Things' },
    ['Old'] = { id = 3, name = 'Olds', cats = {'olds'}, disabled = true },
}
game.constants.item.cosmetic_item_types = {
    ['Skin'] = { cats = {'Weapon skins'} },
}
return game
"""
    )
    cfg = read_lua_module(
        """
local cfg = {}
cfg.i18n = {}
cfg.i18n.categories = {
    runes = 'Runes',
    unique_affix = 'Unique %s',
}
cfg.acquisition_tags = {
    ['league-specific'] = { name = 'League-specific', cat = 'League-specific items' },
}
return cfg
"""
    )
    parser = make_parser({})
    parser.parsed_args = SimpleNamespace(wiki_url=None)
    asked = []

    def missing(titles):
        asked.extend(titles)
        return ["Category:targes", "Category:Unique targes"]

    parser._missing_pages = missing
    parser.check_categories(game, "Module:Game", cfg)
    found = kinds(parser, "Category pages")
    assert (
        game_check.MISSING,
        "`Category:Targes` does not exist (item class `Targe`)",
    ) in found
    assert (
        game_check.CHECK,
        "`Category:Unique targes` does not exist (item class `Targe`, used once a unique of it "
        "is on the wiki)",
    ) in found
    assert len(found) == 2
    for title in (
        "Category:Things",
        "Category:Weapon skins",
        "Category:Runes",
        "Category:League-specific items",
    ):
        assert title in asked
    assert "Category:olds" not in asked
    assert not [t for t in asked if "%" in t]
