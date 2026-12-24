"""
Wiki skills exporter

Overview
===============================================================================

+----------+------------------------------------------------------------------+
| Path     | PyPoE/cli/exporter/wiki/parsers/skill.py                         |
+----------+------------------------------------------------------------------+
| Version  | 1.0.0a0                                                          |
+----------+------------------------------------------------------------------+
| Revision | $Id$                  |
+----------+------------------------------------------------------------------+
| Author   | Omega_K2                                                         |
+----------+------------------------------------------------------------------+

Description
===============================================================================

https://poewiki.net

Agreement
===============================================================================

See PyPoE/LICENSE
"""

# =============================================================================
# Imports
# =============================================================================

# Python
import os
import re
import traceback
import warnings
from collections import OrderedDict, defaultdict
from functools import partialmethod
from typing import Dict, List, Union

# 3rd-party
from PIL import Image

# Self
from PyPoE.cli.core import Msg, console
from PyPoE.cli.exporter import config
from PyPoE.cli.exporter.wiki import parser
from PyPoE.cli.exporter.wiki.handler import ExporterHandler, ExporterResult
from PyPoE.poe import poe1constants as constants
from PyPoE.poe.file.stat_filters import StatFilterFile
from PyPoE.poe.file.translations import StatValue, TranslationFile

# =============================================================================
# Globals
# =============================================================================

__all__ = ["SkillHandler"]


# =============================================================================
# Functions
# =============================================================================

# =============================================================================
# Classes
# =============================================================================


class WikiCondition(parser.WikiCondition):
    COPY_KEYS = (
        "icon",
        "skill_icon",
        "screenshot",
        "skill_screenshot",
    )

    NAME = "Skill"
    INDENT = 40


class SkillHandler(ExporterHandler):
    def __init__(self, sub_parser):
        self.parser = sub_parser.add_parser("skill", help="Export skills data")
        self.parser.set_defaults(func=lambda args: self.parser.print_help())

        skill_sub = self.parser.add_subparsers()
        self.add_default_subparser_filters(sub_parser=skill_sub, cls=SkillParser)

        # Filter
        skill_filter_parser = skill_sub.add_parser("filter", help="Extract skills using filters")
        self.add_default_parsers(
            parser=skill_filter_parser,
            cls=SkillParser,
            func=SkillParser.by_filter,
        )
        skill_filter_parser.add_argument(
            "-ft-n",
            "--filter-name",
            help="Filter by skill name using a regular expression",
            dest="re_name",
        )
        skill_filter_parser.add_argument(
            "-ft-id",
            "--filter-id",
            help="Filter by skill ID using a regular expression",
            dest="re_id",
        )
        skill_filter_parser.add_argument(
            "-ft-t",
            "--filter-type",
            dest="skill_type",
            help="Filter by skill type",
            choices=[k.name for k in constants.SKILL_TYPES],
        )

    def add_default_parsers(self, *args, **kwargs):
        super().add_default_parsers(*args, **kwargs)
        parser = kwargs["parser"]
        self.add_format_argument(parser)
        self.add_image_arguments(parser)


class SkillParserShared(parser.BaseParser):
    _GRANTED_EFFECTS_FILE_NAME = "GrantedEffects.datc64"
    _ACTIVE_SKILLS_FILE_NAME = "ActiveSkills.datc64"
    _GRANTED_EFFECTS_PER_LEVEL_FILE_NAME = "GrantedEffectsPerLevel.datc64"
    _GRANTED_EFFECT_QUALITY_STATS_FILE_NAME = "GrantedEffectQualityStats.datc64"
    _GRANTED_EFFECT_STAT_SETS_PER_LEVEL_FILE_NAME = "GrantedEffectStatSetsPerLevel.datc64"
    _GRANTED_EFFECT_STAT_SETS_FILE_NAME = "GrantedEffectStatSets.datc64"
    _files = [
        _ACTIVE_SKILLS_FILE_NAME,
        _GRANTED_EFFECTS_FILE_NAME,
        _GRANTED_EFFECTS_PER_LEVEL_FILE_NAME,
        _GRANTED_EFFECT_QUALITY_STATS_FILE_NAME,
        _GRANTED_EFFECT_STAT_SETS_PER_LEVEL_FILE_NAME,
        _GRANTED_EFFECT_STAT_SETS_FILE_NAME,
    ]

    # Fields to copy from GrantedEffectsPerLevel.dat64
    _GEPL_COPY = (
        "CostMultiplier",
        "CostAmounts",
        "CostTypes",
        "VaalSouls",
        "VaalStoredUses",
        "SoulGainPreventionDuration",
        "Cooldown",
        "StoredUses",
        "AttackSpeedMultiplier",
        "ManaReservationFlat",
        "ManaReservationPercent",
        "LifeReservationFlat",
        "LifeReservationPercent",
        "AttackTime",
    )

    # Fields to copy from GrantedEffectStatSetsPerLevel.dat64
    _GESSPL_COPY = (
        "SpellCritChance",
        "AttackCritChance",
        "BaseMultiplier",
        "DamageEffectiveness",
    )

    _SKILL_COLUMN_MAP = (
        (
            "CostAmounts",
            {
                "template": "cost_amounts",
                "default": [],
                "condition": lambda v: v and v[0] is not None,
                "format": lambda v: ",".join(map(str, v)),
            },
        ),
        (
            "CostTypes",
            {
                "template": "cost_types",
                "default": [],
                "condition": lambda v: v and v[0] is not None,
                "format": lambda v: ",".join(r["Id"] for r in v),
            },
        ),
        (
            "CostMultiplier",
            {
                "template": "cost_multiplier",
                "format": lambda v: "{0:n}".format(v),
                "skip_active": True,
            },
        ),
        (
            "StoredUses",
            {
                "template": "stored_uses",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v),
            },
        ),
        (
            "Cooldown",
            {
                "template": "cooldown",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v / 1000),
            },
        ),
        (
            "VaalSouls",
            {
                "template": "vaal_souls_requirement",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v),
            },
        ),
        (
            "VaalStoredUses",
            {
                "template": "vaal_stored_uses",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v),
            },
        ),
        (
            "SoulGainPreventionDuration",
            {
                "template": "vaal_soul_gain_prevention_time",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v / 1000),
            },
        ),
        (
            "SpellCritChance",
            {
                "template": "critical_strike_chance",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v / 100),
            },
        ),
        (
            "AttackCritChance",
            {
                "template": "critical_strike_chance",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v / 100),
            },
        ),
        (
            "DamageEffectiveness",
            {
                "template": "damage_effectiveness",
                "format": lambda v: "{0:n}".format(v / 100 + 100),
            },
        ),
        (
            "BaseMultiplier",
            {
                "template": "damage_multiplier",
                "format": lambda v: "{0:n}".format(v / 100 + 100),
            },
        ),
        (
            "AttackSpeedMultiplier",
            {
                "template": "attack_speed_multiplier",
                "format": lambda v: "{0:n}".format(v + 100),
            },
        ),
        (
            "BaseDuration",
            {
                "template": "duration",
                "default": 0,
                "format": lambda v: "{0:n}".format(v / 1000),
            },
        ),
        (
            "ManaReservationFlat",
            {
                "template": "mana_reservation_flat",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v),
            },
        ),
        (
            "ManaReservationPercent",
            {
                "template": "mana_reservation_percent",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v / 100),
            },
        ),
        (
            "LifeReservationFlat",
            {
                "template": "life_reservation_flat",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v),
            },
        ),
        (
            "LifeReservationPercent",
            {
                "template": "life_reservation_percent",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v / 100),
            },
        ),
        (
            "AttackTime",
            {
                "template": "attack_time",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v / 1000),
            },
        ),
    )

    _GEM_EFFECT_COLUMNS = [
        "GrantedEffect",
        "GrantedEffect2",
        "GrantedEffectHardmode",
        "GrantedEffect2Hardmode",
    ]

    _ICON_MAX_DIMENSION = 64

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._skill_stat_filters = None

    @property
    def skill_stat_filter(self):
        """

        Returns
        -------
        StatFilterFile
        """
        if self._skill_stat_filters is None:
            self._skill_stat_filters = StatFilterFile()
            self._skill_stat_filters.read(
                self.file_system.get_file("Metadata/StatDescriptions/skillpopup_stat_filters.txt")
            )

        return self._skill_stat_filters

    def _write_stats(self, infobox, stats_and_values, global_prefix):
        for i, val in enumerate(stats_and_values):
            prefix = "%sstat%s_" % (global_prefix, (i + 1))
            infobox[prefix + "id"] = val[0]
            infobox[prefix + "value"] = val[1]

    def _translate_stats(
        self,
        stats,
        values: Union[List[StatValue], Dict[str, StatValue]],
        trans_file: TranslationFile,
        data: defaultdict,
        stat_order: defaultdict,
    ) -> OrderedDict:
        stats_output: OrderedDict[str, None] = OrderedDict()

        trans_rslt = trans_file.get_translation(
            tags=stats,
            values=values,
            full_result=True,
            lang=config.get_option("language"),
        )
        data["_tr"] = trans_rslt

        data["stats"] = {}

        for j, stats in enumerate(trans_rslt.found_ids):
            values = list(trans_rslt.values[j])
            stats = list(stats)
            values_parsed = list(trans_rslt.values_parsed[j])
            # Skip zero stats again, since some translations might
            # provide them
            while True:
                try:
                    index = values.index(0)
                except ValueError:
                    break

                try:
                    del values[index]
                except IndexError:
                    pass

                try:
                    del values_parsed[index]
                except IndexError:
                    pass

                try:
                    del stats[index]
                except IndexError:
                    pass
            if trans_rslt.values[j] == 0:
                continue
            k = "__".join(stats)
            stats_output[k] = None
            data["stats"]["__".join(stats)] = {
                "line": trans_rslt.found_lines[j],
                "stats": stats,
                "values": values,
                "values_parsed": values_parsed,
            }
            stat_order[k] = trans_rslt.tf_indices[j]
        for stat, value in trans_rslt.missing:
            warnings.warn(f"Missing translation for {stat}")
            stats_output[stat] = None
            data["stats"][stat] = {
                "line": "",
                "stats": [
                    stat,
                ],
                "values": [
                    value,
                ],
                "values_parsed": [
                    value,
                ],
            }
            stat_order[stat] = -1
        return stats_output

    def _resize_icon(self, img: Image):
        max_dimension = max(img.size)
        if max_dimension > self._ICON_MAX_DIMENSION:
            scale = self._ICON_MAX_DIMENSION / max_dimension
            return img.resize(
                (int(img.size[0] * scale), int(img.size[1] * scale)), Image.Resampling.LANCZOS
            )
        return img

    def _skill(self, gra_eff, infobox: OrderedDict, parsed_args):
        if "GrantedEffect" not in self.rr[self._GRANTED_EFFECTS_PER_LEVEL_FILE_NAME].index:
            self.rr[self._GRANTED_EFFECTS_PER_LEVEL_FILE_NAME].build_index("GrantedEffect")
        gra_eff_per_lvl = {}  # Use dict because we want to index by level
        for row in self.rr[self._GRANTED_EFFECTS_PER_LEVEL_FILE_NAME].index["GrantedEffect"][
            gra_eff
        ]:
            gra_eff_per_lvl[row["Level"]] = row
        if len(gra_eff_per_lvl) == 0:
            console('No levels found for "%s". Skipping.' % gra_eff["Id"], msg=Msg.error)
            return

        stat_set = gra_eff["StatSet"]
        if "StatSet" not in self.rr[self._GRANTED_EFFECT_STAT_SETS_PER_LEVEL_FILE_NAME].index:
            self.rr[self._GRANTED_EFFECT_STAT_SETS_PER_LEVEL_FILE_NAME].build_index("StatSet")
        gra_eff_stats_pl = {}
        for row in self.rr[self._GRANTED_EFFECT_STAT_SETS_PER_LEVEL_FILE_NAME].index["StatSet"][
            stat_set
        ]:
            gra_eff_stats_pl[row["GemLevel"]] = row
        if len(gra_eff_stats_pl) == 0:
            console('No level stats found for "%s". Skipping.' % gra_eff["Id"], msg=Msg.error)
            return

        act_skill = gra_eff["ActiveSkill"]
        if act_skill:
            try:
                base_skill_id = (
                    act_skill["TransfigureBase"]["Id"]
                    if act_skill["TransfigureBase"]
                    else act_skill["Id"]
                )
                tf = self.tc[self.skill_stat_filter.skills[base_skill_id].translation_file_path]
            except KeyError as e:
                warnings.warn("Missing active skill in stat files: %s" % e.args[0])
                tf = self.tc["skill_stat_descriptions.csd"]
        else:
            tf = self.tc["gem_stat_descriptions.csd"]

        # reformat the datas we need
        level_data = []
        stat_key_order = {
            "stats": OrderedDict(),
        }
        stat_order = defaultdict()

        # GrantedEffectStatSets.dat64
        const_stats = [untr_stat["Id"] for untr_stat in stat_set["ConstantStats"]]
        impl_stats = [untr_stat["Id"] for untr_stat in stat_set["ImplicitStats"]]
        const_stat_vals = stat_set["ConstantStatsValues"]
        impl_stat_vals = [1 for i in range(len(impl_stats))]

        # Copy per-level stats into level_data
        # Can't assume that gra_eff_per_lvl and gra_eff_stats_pl have the
        # same level numbers, so iterate over all of the levels from both.
        levels = sorted(list(gra_eff_per_lvl.keys() | gra_eff_stats_pl.keys()))
        lvl_effects = None
        lvl_stats = None
        for level in levels:
            data = defaultdict(lambda: None)

            # If a gra_eff_per_lvl record exists for the current level, use it;
            # otherwise, use the previous one.
            if level in gra_eff_per_lvl:
                lvl_effects = gra_eff_per_lvl[level]
            if lvl_effects is None:
                console(
                    f"Missing level data for \"{gra_eff['Id']}\" at level {level}. Skipping.",
                    msg=Msg.error,
                )
                return
            for column in self._GEPL_COPY:
                data[column] = lvl_effects[column]

            # If a gra_eff_stats_pl record exists for the current level, use it;
            # otherwise, use the previous one.
            if level in gra_eff_stats_pl:
                lvl_stats = gra_eff_stats_pl[level]
            if lvl_stats is None:
                console(
                    f"Missing level stats data for \"{gra_eff['Id']}\" at level {level}. Skipping.",
                    msg=Msg.error,
                )
                return
            for column in self._GESSPL_COPY:
                data[column] = lvl_stats[column]

            data["Level"] = level
            data["PlayerLevelReq"] = max(lvl_effects["PlayerLevelReq"], lvl_stats["PlayerLevelReq"])

            stats = [
                r["Id"]
                for stat_index, r in enumerate(lvl_stats["FloatStats"])
                if stat_index < len(lvl_stats["BaseResolvedValues"])
            ] + [r["Id"] for r in lvl_stats["AdditionalStats"]]
            values = defaultdict(lambda: 0)
            for k, v in zip(
                stats + const_stats + impl_stats,
                lvl_stats["BaseResolvedValues"]
                + lvl_stats["AdditionalStatsValues"]
                + const_stat_vals
                + impl_stat_vals,
            ):
                values[k] = values[k] + v

            # Remove 0 (unused) stats
            # This will remove all +0 gem level entries.
            stats = [stat for stat in stats if values[stat]]

            translated_stats = self._translate_stats(
                stats,
                values,
                tf,
                data,
                stat_order,
            )
            for tr_stat in translated_stats.keys():
                stat_key_order["stats"][tr_stat] = translated_stats[tr_stat]

            level_data.append(data)

        # Find static & dynamic stats..

        static = {
            # columns are standard attributes that every skill has
            "columns": set(self._GEPL_COPY + self._GESSPL_COPY),
            # stats are specific to this skill
            "stats": OrderedDict(stat_key_order["stats"]),
            "stat_keys": set(),
        }
        dynamic = {
            "columns": set(),
            "stats": OrderedDict(),
            "stat_keys": set(),
        }

        # Grab the data from the first row of per-level gem data.
        last = level_data[0]

        for data in level_data[1:]:
            for key in list(static["columns"]):
                in_last = key in last
                in_data = key in data
                if not in_last and not in_data:
                    continue
                if in_last != in_data or last[key] != data[key]:
                    static["columns"].remove(key)
                    dynamic["columns"].add(key)
            for key in list(static["stats"]):
                in_last = key in last["stats"]
                in_data = key in data["stats"]
                if not in_last and not in_data:
                    continue

                # Consider a stat dynamic if it changes presence
                # or value between levels.
                if in_last != in_data or (
                    last["stats"][key]["values"] != data["stats"][key]["values"]
                ):
                    del static["stats"][key]
                    dynamic["stats"][key] = None
                    dynamic["stat_keys"].update(
                        last["stats"].get(key, data["stats"].get(key))["stats"]
                    )
            last = data

        # GrantedEffectStatSets.dat64
        const_data = defaultdict()
        const_tr_stats = self._translate_stats(
            [stat for stat in const_stats + impl_stats if stat not in dynamic["stat_keys"]],
            dict(zip(const_stats + impl_stats, const_stat_vals + impl_stat_vals)),
            tf,
            const_data,
            stat_order,
        )

        # Later code that generates the infobox expects static stats to be in static,
        # and to have values in level 0 of the gem.
        # It also expects them to be in the master list in stat_key_order
        for tr_stat in const_tr_stats.keys():
            static["stats"][tr_stat] = const_tr_stats[tr_stat]
            static["stat_keys"].update(const_data["stats"][tr_stat]["stats"])
            level_data[0]["stats"][tr_stat] = const_data["stats"][tr_stat]
            stat_key_order["stats"][tr_stat] = const_tr_stats[tr_stat]

        stat_key_order["stats"] = OrderedDict(
            sorted(
                sorted(stat_key_order["stats"].items(), key=lambda item: item[0]),
                key=lambda item: stat_order[item[0]],
            )
        )

        # Copy BaseDuration Data to skill_level's 'BaseDuration' node where the infobox expects it
        # Add 'BaseDuration' to the list of dynamic columns.
        if "base_skill_effect_duration" in dynamic["stats"].keys():
            dynamic["columns"].add("BaseDuration")
            for row in level_data:
                if "base_skill_effect_duration" in row["stats"]:
                    row["BaseDuration"] = row["stats"]["base_skill_effect_duration"]["values"][0]
        elif "base_skill_effect_duration" in static["stats"].keys():
            static["columns"].add("BaseDuration")
            level_data[0]["BaseDuration"] = level_data[0]["stats"]["base_skill_effect_duration"][
                "values"
            ][0]

        #
        # Output handling for gem infobox
        #
        infobox["id"] = gra_eff["Id"]

        # From ActiveSkills.dat64
        if act_skill:
            if act_skill["DisplayedName"]:
                infobox["name"] = act_skill["DisplayedName"]
            if act_skill["Description"]:
                infobox["description"] = parser.process_keywords(
                    "<br>".join(act_skill["Description"].splitlines())
                )
            if act_skill["WeaponRestriction_ItemClassesKeys"]:
                infobox["item_class_id_restriction"] = ", ".join(
                    [c["Id"] for c in act_skill["WeaponRestriction_ItemClassesKeys"]]
                )

        if gra_eff["IsSupport"]:
            if gra_eff["SupportName"]:
                infobox["name"] = gra_eff["SupportName"]
            if gra_eff["SupportDescription"]:
                infobox["description"] = parser.process_keywords(
                    "<br>".join(gra_eff["SupportDescription"].splitlines())
                )
            infobox["is_support"] = True
        else:
            infobox["cast_time"] = gra_eff["CastTime"] / 1000
        if gra_eff["SupportGemLetter"]:
            infobox["support_gem_letter"] = gra_eff["SupportGemLetter"]
        if gra_eff["Attribute"] != constants.ATTRIBUTES.NONE:
            infobox["primary_attribute"] = gra_eff["Attribute"].name_lower

        # Determine the maximum level of the skill
        gem_effect = next(
            (
                next(iter(self.rr["GemEffects.dat64"].index[key][gra_eff]))
                for key in self._GEM_EFFECT_COLUMNS
                if gra_eff in self.rr["GemEffects.dat64"].index[key]
            ),
            None,
        )
        skill_gem = (
            next(iter(self.rr["SkillGems.dat64"].index["GemVariants"][gem_effect]), None)
            if gem_effect
            else None
        )
        max_gem_levels = None
        if skill_gem:
            gem_levels = self.rr["ItemExperiencePerLevel.dat64"].index["ItemExperienceType"][
                skill_gem["ExperienceProgression"]
            ]
            max_gem_levels = len(gem_levels) if gem_levels else 1
        max_level = (
            len(level_data) if max_gem_levels is None else min(max_gem_levels, len(level_data))
        )
        if max_level > 1:
            infobox["max_level"] = max_level

        #
        # Quality stats
        #
        qual_stats = []
        for row in self.rr[self._GRANTED_EFFECT_QUALITY_STATS_FILE_NAME]:
            if row["GrantedEffectsKey"] == gra_eff:
                qual_stats.append(row)

        for row in qual_stats:
            prefix = "quality_type1_"

            # Quality stat data
            stat_ids = [r["Id"] for r in row["StatsKeys"]]

            abs_stats = [abs(v) for v in row["StatsValuesPermille"]]
            lowest = max(50, min(1000, min(abs_stats)))
            breakpoints = [
                str(v) for v in sorted(set(1000 / v for v in abs_stats if v and v < 1000))
            ]

            bp_tr = tf.get_translation(
                tags=stat_ids,
                values=[v / lowest for v in row["StatsValuesPermille"]],
                full_result=True,
                lang=config.get_option("language"),
            )
            q40_tr = tf.get_translation(
                tags=stat_ids,
                values=[v / 25 for v in row["StatsValuesPermille"]],
                full_result=True,
                lang=config.get_option("language"),
            )

            # Use the translation that shows the most values
            # e.g. "(5-100)% chance to not pierce" rather than "Cannot pierce"
            qtr = (
                q40_tr
                if sum(len(ts.tags) for ts in q40_tr.string_instances)
                >= sum(len(ts.tags) for ts in bp_tr.string_instances)
                else bp_tr
            )

            lines = []
            for ts in qtr.string_instances:
                values = []
                for stat_id in ts.translation.ids:
                    try:
                        v = row["StatsValuesPermille"][stat_ids.index(stat_id)]
                        values.append((v / 1000, v / 50))
                    except ValueError:
                        values.append(0)
                lines.extend(
                    ts.format_string(
                        values=values,
                        is_range=[bool(v) for v in values],
                        custom_formatter=str,
                    ).string.split("\n")
                )

            infobox[prefix + "stat_text"] = parser.process_keywords(self._format_lines(lines))
            if breakpoints:
                infobox[prefix + "breakpoints"] = ",".join(breakpoints)

            self._write_stats(
                infobox,
                zip(stat_ids, row["StatsValuesPermille"]),
                prefix,
            )

        #
        # Special Static Stats like Costs or Duration
        #

        # Don't add columns that are zero/default
        for column, column_data in self._SKILL_COLUMN_MAP:
            if column not in static["columns"]:
                continue

            default = column_data.get("default")
            if column in gra_eff_per_lvl[levels[0]].keys():
                raw_value = gra_eff_per_lvl[levels[0]][column]
            elif column in gra_eff_stats_pl[levels[0]].keys():
                raw_value = gra_eff_stats_pl[levels[0]][column]
            else:
                raw_value = level_data[0][column]

            if default is not None and raw_value == column_data["default"]:
                continue

            df = column_data.get("skip_active")
            if df is not None and not gra_eff["IsSupport"]:
                continue
            infobox["static_" + column_data["template"]] = column_data["format"](raw_value)

        # Normal stats
        # TODO: Loop properly - some stats not available at level 0
        stats = []
        values = []
        lines = []
        for key in stat_key_order["stats"]:
            if key in static["stats"]:
                try:
                    sdict = level_data[0]["stats"][key]
                except KeyError:
                    sdict = level_data[-1]["stats"][key]
                line = (
                    None
                    if any(stat_key in dynamic["stat_keys"] for stat_key in sdict["stats"])
                    else sdict["line"]
                )
                stats.extend(sdict["stats"])
                values.extend(sdict["values"])
            elif key in dynamic["stats"]:
                try:
                    stat_dict_max = level_data[max_level - 1]["stats"][key]
                except (KeyError, IndexError):
                    maxerr = True
                else:
                    maxerr = False

                # Stat was 0
                try:
                    stat_dict = level_data[0]["stats"][key]
                except (KeyError, IndexError):
                    minerr = True
                else:
                    minerr = False

                if not maxerr and not minerr:
                    stat_ids = stat_dict["stats"]
                elif maxerr and not minerr:
                    stat_ids = stat_dict["stats"]
                    stat_dict_max = {"values": [0] * len(stat_ids)}
                elif not maxerr and minerr:
                    stat_ids = stat_dict_max["stats"]
                    stat_dict = {"values": [0] * len(stat_ids)}
                elif maxerr and minerr:
                    console(
                        f'{gra_eff["Id"]} - Neither min or max level value available for "{key}".'
                        " Investigate.",
                        msg=Msg.warning,
                    )
                    continue

                tr_values = []
                for j, value in enumerate(stat_dict["values"]):
                    tr_values.append((value, stat_dict_max["values"][j]))

                # Should only be one
                line = tf.get_translation(stat_ids, tr_values, lang=config.get_option("language"))
                line = line[0] if line else ""

            if line:
                lines.append(line)

        self._write_stats(infobox, zip(stats, values), "static_")

        # Add the attack damage stat from the game data
        if act_skill:
            field_stats = (
                # (
                #     ('DamageEffectiveness', ),
                #     ('active_skill_attack_damage_final_permyriad', ),
                #     0,
                # ),
                # (
                #     ('BaseMultiplier', ),
                #     ('active_skill_attack_damage_final_permyriad', ),
                #     0,
                # ),
                # (
                #    ('BaseDuration', ),
                #    ('base_skill_effect_duration', ),
                #    0,
                # ),
            )
            added = []
            for value_keys, tags, default in field_stats:
                values = [
                    (level_data[0][key], level_data[max_level - 1][key]) for key in value_keys
                ]
                # Account for default (0 = 100%)
                if values[0] != default:
                    added.extend(
                        tf.get_translation(
                            tags=tags,
                            values=values,
                            lang=config.get_option("language"),
                        )
                    )

            if added:
                lines = added + lines

        infobox["stat_text"] = parser.process_keywords(self._format_lines(lines))

        #
        # Output handling for progression
        #

        # Body
        for i, row in enumerate(level_data):
            prefix = "level%s" % (i + 1)
            infobox[prefix] = row["Level"]

            # In 3.21 the level requirement is a float so we need to cast it to int
            if "PlayerLevelReq" in row and row["PlayerLevelReq"] == int(row["PlayerLevelReq"]):
                row["PlayerLevelReq"] = int(row["PlayerLevelReq"])
            # If its not a whole number, raise error, just to be safe
            if "PlayerLevelReq" in row and row["PlayerLevelReq"] % 1 != 0:
                console(
                    f"{gra_eff['Id']} level requirement for level {row['Level']} is {row['PlayerLevelReq']}",
                    msg=Msg.warning,
                )

            prefix += "_"
            infobox[prefix + "level_requirement"] = row["PlayerLevelReq"]

            # Column handling
            for column, column_data in self._SKILL_COLUMN_MAP:
                if column not in dynamic["columns"] or row[column] is None:
                    continue
                if "condition" in column_data and not column_data["condition"](row[column]):
                    continue
                # Removed the check of defaults on purpose, makes sense
                # to add the info since it is dynamically changed
                infobox[prefix + column_data["template"]] = column_data["format"](row[column])

            # Stat handling
            lines = []
            values = []
            stats = []
            for key in stat_key_order["stats"]:
                if key not in dynamic["stats"]:
                    continue

                try:
                    stat_dict = row["stats"][key]
                # No need to add stat that don't exist at specific levels
                except KeyError:
                    continue
                # Don't add empty lines
                if stat_dict["line"]:
                    lines.append(stat_dict["line"])
                stats.extend(stat_dict["stats"])
                values.extend(stat_dict["values"])
            if lines:
                infobox[prefix + "stat_text"] = parser.strip_keywords(self._format_lines(lines))
            self._write_stats(
                infobox,
                [(s, v) for s, v in zip(stats, values) if s not in static["stat_keys"]],
                prefix,
            )

        # Skill icon
        if act_skill:
            skill_name = act_skill["DisplayedName"]
            base_skill_name = (
                act_skill["TransfigureBase"]["DisplayedName"]
                if act_skill["TransfigureBase"]
                else skill_name
            )
            skill_icon = act_skill["Icon_DDSFile"]
            base_skill_icon = (
                act_skill["TransfigureBase"]["Icon_DDSFile"]
                if act_skill["TransfigureBase"]
                else skill_icon
            )
            icon_name = skill_name if skill_icon != base_skill_icon else base_skill_name

        if gra_eff["IsSupport"]:
            skill_name = gra_eff["SupportName"]
            skill_icon = gra_eff["SupportIcon"]
            icon_name = re.sub(
                r".*GenericSupportEffect(\w+)\.dds",
                r"Generic Support Effect \g<1>",
                skill_icon,
                count=1,
            )

        if icon_name:
            if parsed_args.store_images:
                if skill_icon:
                    self._write_dds(
                        data=self.file_system.get_file(skill_icon),
                        out_path=os.path.join(
                            self._img_path, "%s skill icon.dds" % (icon_name or gra_eff["Id"])
                        ),
                        parsed_args=parsed_args,
                        process=self._resize_icon,
                    )
            if icon_name != skill_name:
                infobox["icon"] = icon_name


class SkillParser(SkillParserShared):
    _skill_column_index_filter = partialmethod(
        parser.BaseParser._column_index_filter,
        error_msg="Several skills have not been found:\n%s",
    )

    def by_id(self, parsed_args):
        return self.export(
            parsed_args,
            self._skill_column_index_filter(
                dat_file_name=self._GRANTED_EFFECTS_FILE_NAME,
                column_id="Id",
                arg_list=parsed_args.id,
            ),
        )

    def by_name(self, parsed_args):
        granted_effects = {}
        missing = {}

        if "DisplayedName" not in self.rr[self._ACTIVE_SKILLS_FILE_NAME].index:
            self.rr[self._ACTIVE_SKILLS_FILE_NAME].build_index("DisplayedName")
        if "ActiveSkill" not in self.rr[self._GRANTED_EFFECTS_FILE_NAME].index:
            self.rr[self._GRANTED_EFFECTS_FILE_NAME].build_index("ActiveSkill")
        if "SupportName" not in self.rr[self._GRANTED_EFFECTS_FILE_NAME].index:
            self.rr[self._GRANTED_EFFECTS_FILE_NAME].build_index("SupportName")
        for name in parsed_args.name:
            if name in self.rr[self._ACTIVE_SKILLS_FILE_NAME].index["DisplayedName"]:
                for skill in self.rr[self._ACTIVE_SKILLS_FILE_NAME].index["DisplayedName"][name]:
                    if skill["DisplayedName"]:
                        for ge in self.rr[self._GRANTED_EFFECTS_FILE_NAME].index["ActiveSkill"][
                            skill
                        ]:
                            granted_effects[ge["Id"]] = ge
            elif name in self.rr[self._GRANTED_EFFECTS_FILE_NAME].index["SupportName"]:
                for ge in self.rr[self._GRANTED_EFFECTS_FILE_NAME].index["SupportName"][name]:
                    granted_effects[ge["Id"]] = ge
            else:
                missing[name] = True

        if missing:
            error_msg = "Several skills have not been found:\n%s"
            console(error_msg % "\n".join(missing.keys()), msg=Msg.warning)

        return self.export(
            parsed_args,
            granted_effects.values(),
        )

    def by_rowid(self, parsed_args):
        return self.export(
            parsed_args,
            self.rr[self._GRANTED_EFFECTS_FILE_NAME][parsed_args.start : parsed_args.end],
        )

    def by_filter(self, parsed_args):
        if parsed_args.re_name:
            parsed_args.re_name = re.compile(parsed_args.re_name, flags=re.UNICODE)
        if parsed_args.re_id:
            parsed_args.re_id = re.compile(parsed_args.re_id, flags=re.UNICODE)

        granted_effects = []
        for ge in self.rr[self._GRANTED_EFFECTS_FILE_NAME]:
            if parsed_args.re_name and not (
                ge["ActiveSkill"]
                and ge["ActiveSkill"]["DisplayedName"]
                and parsed_args.re_name.search(ge["ActiveSkill"]["DisplayedName"])
                or ge["SupportName"]
                and parsed_args.re_name.search(ge["SupportName"])
            ):
                continue
            if parsed_args.re_id and not parsed_args.re_id.search(ge["Id"]):
                continue
            if (
                parsed_args.skill_type == constants.SKILL_TYPES.ACTIVE.name
                and ge["ActiveSkill"] is None
            ):
                continue
            if parsed_args.skill_type == constants.SKILL_TYPES.SUPPORT.name and not ge["IsSupport"]:
                continue
            granted_effects.append(ge)

        return self.export(parsed_args, granted_effects)

    def export(self, parsed_args, skills):
        r = ExporterResult()

        if not skills:
            console(
                "No skills found for the specified parameters. Quitting.",
                msg=Msg.warning,
            )
            return r
        console("Found %s skills." % len(skills))

        console("Accessing additional data...")
        self._image_init(parsed_args=parsed_args)
        for key in self._GEM_EFFECT_COLUMNS:
            self.rr["GemEffects.dat64"].build_index(key)
        self.rr["SkillGems.dat64"].build_index("GemVariants")
        self.rr["ItemExperiencePerLevel.dat64"].build_index("ItemExperienceType")

        console("Processing skills...")
        for skill in skills:
            data = OrderedDict()
            try:
                self._skill(gra_eff=skill, infobox=data, parsed_args=parsed_args)
            except Exception:
                console(
                    f"Error when parsing skill \"{skill['Id']}\" at {skill.rowid}:", msg=Msg.error
                )
                console(traceback.format_exc(), msg=Msg.error)

            cond = WikiCondition(
                data=data,
                cmdargs=parsed_args,
            )
            if not ("id" in data):
                continue
            r.add_result(
                text=cond,
                out_file="skill_%s.txt" % data["id"],
                wiki_page=[
                    {
                        "page": "Skill:" + self._format_wiki_title(data["id"]),
                        "condition": cond,
                    },
                ],
                wiki_message="Skill updater",
            )

        return r
