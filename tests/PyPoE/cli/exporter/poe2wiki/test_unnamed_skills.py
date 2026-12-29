"""
Tests for gems whose text comes from additional skills without a name in the PoE2 item exporter

They use fake .dat rows with the values of game version 1.0.1.2.2, so they don't need the game
files.
"""

from argparse import Namespace
from collections import OrderedDict, defaultdict

import pytest

from PyPoE.cli.exporter.poe2wiki.parsers.item import ItemsParser
from PyPoE.poe.file.translations import TranslationFile

STAT_DESCRIPTIONS = """
description
    1 skill_specific_stat_description_mode
    1
        # "Shade duration is {0} seconds" milliseconds_to_seconds 1
description
    1 active_skill_base_area_of_effect_radius
    2
        # gem_quality "{0:+d} metres to explosion radius" divide_by_ten_1dp_if_required 1
        # "Explosion radius is {0} metres" divide_by_ten_1dp_if_required 1
description
    1 apply_modifiers_to_damage_with_shades
    1
        1|# "Modifiers to Shade damage apply to explosion damage"
description
    1 base_skill_effect_duration
    1
        # "Shade duration is {0} seconds" milliseconds_to_seconds 1
description
    1 support_no_cost
    1
        1|# "Supported Skills Cost nothing"
"""
SHADE_DURATION = "Shade duration is 2 seconds"
EXPLOSION_DAMAGE = [350, 385, 424, 463, 501, 541, 581, 619, 654, 692]
EXPLOSION_DAMAGE += [732, 775, 822, 872, 926, 985, 1047, 1115, 1189, 1268]


class Row(defaultdict):
    """Fake .dat row. Columns that a test doesn't need are None."""

    def __init__(self, **columns):
        super().__init__(lambda: None, columns)

    # Like the real ones, rows are only equal to themselves
    __eq__ = object.__eq__
    __hash__ = object.__hash__


def ids(*names):
    return [Row(Id=name) for name in names]


class Exporter:
    def __init__(self):
        self.parser = object.__new__(ItemsParser)
        self.parser.rr = self.rr = defaultdict(list)
        translations = TranslationFile()
        translations.read(STAT_DESCRIPTIONS.replace("    ", "\t").encode("utf-16"))
        self.parser.tc = {"stats.csd": translations}
        self.parser._parsed_args = Namespace(store_images=False)

    def add_skill(self, id, types=(), constants=None, implicit=(), damage=None, **columns):
        constants = constants or {}
        stat_set = Row(
            Id=id,
            ConstantStats=ids(*constants),
            ConstantStatsValues=list(constants.values()),
            ImplicitStats=ids(*implicit),
            IgnoredStats=[],
            Label=columns.pop("Label", None),
        )
        skill = Row(
            Id=id,
            ActiveSkill=Row(
                DisplayedName=columns.pop("DisplayedName", ""),
                StatDescription="stats.csd",
                ActiveSkillTypes=ids(*types),
            ),
            StatSet=stat_set,
            AdditionalStatSets=[],
            IsSupport=columns.pop("IsSupport", False),
            CastTime=1000,
            CostTypes=[],
        )
        for i in range(20):
            self.rr["GrantedEffectStatSetsPerLevel.dat64"].append(
                Row(
                    StatSet=stat_set,
                    GemLevel=i + 1,
                    ActorLevel=1 + i * 5,
                    FloatStats=[],
                    BaseResolvedValues=[],
                    AdditionalStats=[],
                    AdditionalStatsValues=[],
                    SpellCritChance=0,
                    AttackCritChance=0,
                    BaseMultiplier=(damage[i] - 100) * 100 if damage else 0,
                )
            )
            self.rr["GrantedEffectsPerLevel.dat64"].append(
                Row(
                    **{
                        "GrantedEffect": skill,
                        "Level": i + 1,
                        "ActorLevel": 1 + i * 5,
                        "Cooldown": 0,
                        "StoredUses": 0,
                        "CostAmounts": [],
                        "CostMultiplier": 100,
                        "VaalSouls": 0,
                        "VaalStoredUses": 0,
                        "SoulGainPreventionDuration": 0,
                        "AttackSpeedMultiplier": 0,
                        "Reservation": 0,
                        "AttackTime": 0,
                        **columns,
                    }
                )
            )
        return skill

    def infobox(self, main_skill, additional_skills):
        infobox = OrderedDict()
        self.parser._skill(
            gra_eff=main_skill,
            infobox=infobox,
            parsed_args=self.parser._parsed_args,
            max_level=20,
        )
        before = infobox.copy()
        self.parser._add_unnamed_skills(infobox, additional_skills)
        return before, infobox


@pytest.fixture
def exporter(monkeypatch):
    monkeypatch.setattr(
        "PyPoE.cli.exporter.poe2wiki.parsers.skill.config.get_option", lambda key: "English"
    )
    return Exporter()


@pytest.fixture
def shadow_illusion(exporter):
    main = exporter.add_skill("ShadowIllusionPlayer", implicit=["base_deal_no_damage"])
    spawn = exporter.add_skill(
        "ShadowIllusionSpawnPlayer",
        types=["Triggered", "Cooldown"],
        constants={"base_skill_effect_duration": 2000},
        Cooldown=4000,
        StoredUses=3,
    )
    explosion = exporter.add_skill(
        "ExplodeShadowIllusionPlayer",
        types=["Attack", "Triggered"],
        constants={
            "skill_specific_stat_description_mode": 2000,
            "active_skill_base_area_of_effect_radius": 30,
        },
        implicit=["apply_modifiers_to_damage_with_shades"],
        damage=EXPLOSION_DAMAGE,
    )
    exporter.rr["GrantedEffectQualityStats.dat64"].append(
        Row(
            GrantedEffectsKey=explosion,
            StatsKeys=ids("active_skill_base_area_of_effect_radius"),
            StatsValuesPermille=[200],
        )
    )
    return main, [spawn, explosion]


def test_shadow_illusion(exporter, shadow_illusion):
    _, infobox = exporter.infobox(*shadow_illusion)
    assert infobox["static_cooldown"] == "4"
    assert infobox["static_stored_uses"] == "3"
    assert infobox["quality_type1_stat_text"] == "+(0.02-0.4) metres to explosion radius"
    assert infobox["stat_text"].split("<br>") == [
        SHADE_DURATION,
        SHADE_DURATION,
        "Explosion radius is 3 metres",
        "Modifiers to Shade damage apply to explosion damage",
    ]


def test_damage_per_level(exporter, shadow_illusion):
    before, infobox = exporter.infobox(*shadow_illusion)
    assert before["static_damage_multiplier"] == "100"
    assert "static_damage_multiplier" not in infobox
    assert infobox["level18_damage_multiplier"] == "1115"
    damage = [infobox[f"level{i}_damage_multiplier"] for i in range(1, 21)]
    assert damage == [str(value) for value in EXPLOSION_DAMAGE]


def test_own_values_are_kept(exporter, shadow_illusion):
    before, infobox = exporter.infobox(*shadow_illusion)
    changed = {key for key in before if before[key] != infobox.get(key)}
    assert changed == {"static_damage_multiplier", "stat_text"}


def test_gem_with_own_text(exporter, shadow_illusion):
    main = exporter.add_skill("OwnText", constants={"base_skill_effect_duration": 2000})
    before, infobox = exporter.infobox(main, shadow_illusion[1])
    assert infobox == before


@pytest.mark.parametrize(
    "columns",
    [{"IsSupport": True}, {"DisplayedName": "Explosion"}, {"Label": Row(Text="Explosion")}],
)
def test_other_additional_skills(exporter, columns):
    main = exporter.add_skill("Main")
    other = exporter.add_skill("Other", constants={"support_no_cost": 1}, Cooldown=4000, **columns)
    before, infobox = exporter.infobox(main, [other])
    assert infobox == before
