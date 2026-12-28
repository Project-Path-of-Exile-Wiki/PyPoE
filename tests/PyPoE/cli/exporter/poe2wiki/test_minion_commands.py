"""
Tests for the commands of minion gems in the PoE2 item exporter

They use fake .dat rows with the values of game version 1.0.1.2.2, so they don't need the game
files.
"""

from collections import defaultdict

import pytest

from PyPoE.cli.exporter.poe2wiki.parsers.item import ItemsParser
from PyPoE.poe.file.translations import TranslationFile

STAT_DESCRIPTIONS = """
description
    2 spell_minimum_base_lightning_damage spell_maximum_base_lightning_damage
    1
        # # "Deals {0} to {1} Lightning Damage"
description
    2 spell_minimum_added_cold_damage spell_maximum_added_cold_damage
    1
        # # "Ice Armour deals {0} to {1} Cold damage to enemies"
description
    1 command_minion_target_ally_below_x_life
    1
        # "Can target Minions with {0} Life or less"
description
    1 base_skill_effect_duration
    1
        # "Duration is {0} seconds" milliseconds_to_seconds 1
"""


class Row(defaultdict):
    """Fake .dat row. Columns that a test doesn't need are None."""

    def __init__(self, **columns):
        super().__init__(lambda: None, columns)

    # Like the real ones, rows are only equal to themselves
    __eq__ = object.__eq__
    __hash__ = object.__hash__


class Table(list):
    @property
    def index(self):
        return {"Id": {row["Id"]: row for row in self}}


def ids(*names):
    return [Row(Id=name) for name in names]


class Exporter:
    """An ItemsParser with one command and the skill its minion uses for it"""

    def __init__(self, monkeypatch, name, minion_skill, stat_set, levels, cooldown, cast_time):
        monkeypatch.setattr(
            "PyPoE.cli.exporter.poe2wiki.parsers.skill.config.get_option", lambda key: "English"
        )
        monkeypatch.setattr(ItemsParser, "_COMMAND_MINION_SKILLS", {"Command": minion_skill})

        self.rr = defaultdict(Table)
        self.rr["GameConstants.dat64"].append(
            Row(Id="SkillDamageBaseEffectiveness", Value=3885209, Divisor=1000000)
        )
        self.rr["MinionGemLevelScaling.dat64"].extend(
            Row(GemLevel=i, MinionLevel=i * 2) for i in range(1, 41)
        )
        self.command = self.add_skill(
            "Command", "Command: {0} ", {}, [{}] * 20, 0, 1250, [[i] for i in range(15, 35)]
        )
        self.add_skill(minion_skill, name, stat_set, levels, cooldown, cast_time)

        self.parser = object.__new__(ItemsParser)
        self.parser.rr = self.rr
        translations = TranslationFile()
        translations.read(STAT_DESCRIPTIONS.replace("    ", "\t").encode("utf-16"))
        self.parser.tc = {"stats.csd": translations}
        self.parser._parsed_args = None

    def add_skill(self, id, name, stat_set, levels, cooldown, cast_time, costs=None):
        stat_set = Row(
            **{
                "Id": id,
                "ConstantStats": [],
                "ConstantStatsValues": [],
                "ImplicitStats": [],
                "IgnoredStats": [],
                "BaseEffectiveness": 1.0,
                "IncrementalEffectiveness": 0.0,
                "DamageIncrementalEffectiveness": 0.0,
                **stat_set,
            }
        )
        skill = Row(
            Id=id,
            ActiveSkill=Row(
                DisplayedName=name,
                Description="",
                StatDescription="stats.csd",
                ActiveSkillTypes=ids("Spell"),
            ),
            StatSet=stat_set,
            AdditionalStatSets=[],
            CastTime=cast_time,
            CostTypes=ids("Mana") if costs else [],
        )
        self.rr["GrantedEffects.dat64"].append(skill)
        for i, level in enumerate(levels):
            row = {
                "GemLevel": i + 1,
                "ActorLevel": 1 + i * 2,
                "FloatStats": [],
                "FloatStatsValues": [],
                "BaseResolvedValues": [],
                "AdditionalStats": [],
                "AdditionalStatsValues": [],
                "StatInterpolations": [],
                "SpellCritChance": 0,
                "AttackCritChance": 0,
                "BaseMultiplier": 0,
                **level,
            }
            self.rr["GrantedEffectStatSetsPerLevel.dat64"].append(Row(StatSet=stat_set, **row))
            self.rr["GrantedEffectsPerLevel.dat64"].append(
                Row(
                    GrantedEffect=skill,
                    Level=i + 1,
                    ActorLevel=1 + i * 2,
                    Cooldown=cooldown,
                    CostAmounts=costs[i] if costs else [],
                    CostMultiplier=100,
                    VaalSouls=0,
                    VaalStoredUses=0,
                    SoulGainPreventionDuration=0,
                    StoredUses=0,
                    AttackSpeedMultiplier=0,
                    Reservation=0,
                    AttackTime=0,
                )
            )
        return skill

    def section(self):
        return self.parser._skill_section(self.command, self.command["StatSet"])


DEATH_STORM_STATS = {
    "BaseEffectiveness": 9.0,
    "IncrementalEffectiveness": 0.25,
    "DamageIncrementalEffectiveness": 0.0415,
    "ConstantStats": ids("base_skill_effect_duration"),
    "ConstantStatsValues": [6000],
}
DEATH_STORM_LEVEL = {
    "FloatStats": ids("spell_minimum_base_lightning_damage", "spell_maximum_base_lightning_damage"),
    "FloatStatsValues": [0.3, 1.7],
    "BaseResolvedValues": [10, 59],
    "StatInterpolations": [3, 3],
    "SpellCritChance": 1000,
}
ICE_ARMOUR_STATS = {
    "BaseEffectiveness": 0.85,
    "IncrementalEffectiveness": 0.25,
    "DamageIncrementalEffectiveness": 0.0345,
    "ConstantStats": ids("base_skill_effect_duration"),
    "ConstantStatsValues": [4000],
}
ICE_ARMOUR_LEVEL = {
    "FloatStats": ids("spell_minimum_added_cold_damage", "spell_maximum_added_cold_damage"),
    "FloatStatsValues": [0.8, 1.2],
    # Made up; the ones of the game are too high for the minion as well
    "BaseResolvedValues": [1000, 2000],
    "StatInterpolations": [3, 3],
}


@pytest.fixture
def death_storm(monkeypatch):
    return Exporter(
        monkeypatch, "Death Storm", "DeathStorm", DEATH_STORM_STATS, [DEATH_STORM_LEVEL], 5000, 2000
    )


@pytest.fixture
def ice_armour(monkeypatch):
    return Exporter(
        monkeypatch,
        "Ice Armour",
        "IceArmour",
        ICE_ARMOUR_STATS,
        [ICE_ARMOUR_LEVEL] * 20,
        6000,
        1000,
    )


# The expected damage is from the tooltips in the game
@pytest.mark.parametrize(
    "skill, gem_level, damage", [("death_storm", 17, [371, 2104]), ("ice_armour", 13, [45, 67])]
)
def test_minion_damage(request, skill, gem_level, damage):
    parser = request.getfixturevalue(skill).parser
    row = parser.rr["GrantedEffectStatSetsPerLevel.dat64"][-1]
    level = parser._minion_levels()[gem_level - 1]
    assert parser._get_level_stats(row, level)[1] == damage
    # Other skills keep the values of the row
    assert parser._get_level_stats(row)[1] == row["BaseResolvedValues"]


def test_command_with_one_level(death_storm):
    assert death_storm.section().split("<br>") == [
        "<big>{{c|gem|Command: Death Storm}}</big>",
        "{{c|gemproperty|Cost:}} {{c|value|(15-34) Mana}}",
        "{{c|gemproperty|Cooldown Time:}} {{c|value|5.00 sec}}",
        "{{c|gemproperty|Cast Time:}} {{c|value|2.0 sec}}",
        "{{c|gemproperty|Critical Hit Chance:}} {{c|value|10.00%}}",
        "Deals (14-551) to (77-3121) Lightning Damage",
        "Duration is 6 seconds",
    ]


def test_command_with_many_levels(ice_armour):
    assert ice_armour.section().split("<br>") == [
        "<big>{{c|gem|Command: Ice Armour}}</big>",
        "{{c|gemproperty|Cost:}} {{c|value|(15-34) Mana}}",
        "{{c|gemproperty|Cooldown Time:}} {{c|value|6.00 sec}}",
        "{{c|gemproperty|Cast Time:}} {{c|value|1.0 sec}}",
        "Ice Armour deals (3-107) to (5-160) Cold damage to enemies",
        "Duration is 4 seconds",
    ]


def test_command_without_damage_or_duration(monkeypatch):
    exporter = Exporter(monkeypatch, "Enrage", "Enrage", {}, [{}], 4000, 1000)
    assert exporter.section().split("<br>") == [
        "<big>{{c|gem|Command: Enrage}}</big>",
        "{{c|gemproperty|Cost:}} {{c|value|(15-34) Mana}}",
        "{{c|gemproperty|Cooldown Time:}} {{c|value|4.00 sec}}",
        "{{c|gemproperty|Cast Time:}} {{c|value|1.0 sec}}",
    ]


def test_command_with_unknown_values(monkeypatch):
    """The command's own values are kept if the ones of the minion are between two rows"""
    level = {
        "AdditionalStats": ids("base_skill_effect_duration"),
        "AdditionalStatsValues": [0],
        "StatInterpolations": [2],
    }
    exporter = Exporter(monkeypatch, "Navira's Embrace", "Embrace", {}, [level] * 2, 15000, 2000)
    assert exporter.section().split("<br>") == [
        "<big>{{c|gem|Command: Navira's Embrace}}</big>",
        "{{c|gemproperty|Cost:}} {{c|value|(15-34) Mana}}",
        "{{c|gemproperty|Cast Time:}} {{c|value|1.25 sec}}",
    ]
