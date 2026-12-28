"""
Wiki skills exporter

Overview
===============================================================================

+----------+------------------------------------------------------------------+
| Path     | PyPoE/cli/exporter/poe2wiki/parsers/skill.py                     |
+----------+------------------------------------------------------------------+
| Version  | 1.0.0a0                                                          |
+----------+------------------------------------------------------------------+
| Revision | $Id$                  |
+----------+------------------------------------------------------------------+
| Author   | Omega_K2                                                         |
+----------+------------------------------------------------------------------+

Description
===============================================================================

https://poe2wiki.net

Agreement
===============================================================================

See PyPoE/LICENSE
"""

# =============================================================================
# Imports
# =============================================================================

# Python
import os
import posixpath
import re
import traceback
import warnings
from collections import OrderedDict, defaultdict
from typing import Dict, List, Union

# Self
from PyPoE.cli.core import Msg, console
from PyPoE.cli.exporter import config
from PyPoE.cli.exporter.poe2wiki import parser
from PyPoE.cli.exporter.poe2wiki.handler import ExporterHandler, ExporterResult
from PyPoE.poe.file.stat_filters import StatFilterFile
from PyPoE.poe.file.translations import StatValue, TranslationFile
from PyPoE.poe.sim.poe2formula import gem_stat_requirement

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


class SkillHandler(ExporterHandler):
    def __init__(self, sub_parser):
        self.parser = sub_parser.add_parser("skill", help="Skill data Exporter")
        self.parser.set_defaults(func=lambda args: self.parser.print_help())
        skill_sub = self.parser.add_subparsers()

        s_id = skill_sub.add_parser(
            "by_id",
            help="Extract skill information by id.",
        )
        self.add_default_parsers(
            parser=s_id,
            cls=SkillParser,
            func=SkillParser.by_id,
        )
        s_id.add_argument(
            "skill_id",
            help="Id of the area, can be specified multiple times.",
            nargs="+",
        )

        # by row ID
        s_rid = skill_sub.add_parser("by_row", help="Extract skills by rowid.")
        self.add_default_parsers(
            parser=s_rid,
            cls=SkillParser,
            func=SkillParser.by_rowid,
        )
        s_rid.add_argument(
            "start",
            help="Starting index",
            nargs="?",
            type=int,
            default=0,
        )
        s_rid.add_argument(
            "end",
            nargs="?",
            help="Ending index",
            type=int,
        )

        # by skill name
        s_name = skill_sub.add_parser("by_name", help="Extract skills by active skill name.")
        self.add_default_parsers(
            parser=s_name,
            cls=SkillParser,
            func=SkillParser.by_name,
        )
        s_name.add_argument(
            "name",
            help=(
                "Visible name (i.e. the name you see in game). Can be "
                "specified multiple times. If not specified all named "
                "skills will be exported"
            ),
            nargs="*",
            type=str,
        )

        # by gem name
        s_gem = skill_sub.add_parser("by_gem", help="Extract skills by gem name.")
        self.add_default_parsers(
            parser=s_gem,
            cls=SkillParser,
            func=SkillParser.by_gem,
        )
        s_gem.add_argument(
            "name",
            help=(
                "Visible name (i.e. the name you see in game). Can be "
                "specified multiple times. If not specified all named "
                "skills will be exported"
            ),
            nargs="*",
            type=str,
        )

    def add_default_parsers(self, *args, **kwargs):
        super().add_default_parsers(*args, **kwargs)
        self.add_format_argument(kwargs["parser"])
        self.add_image_arguments(kwargs["parser"])
        kwargs["parser"].add_argument(
            "--allow-skill-gems",
            action="store_true",
            help="Disable the check that prevents skill gems skill from being exported.",
            dest="allow_skill_gems",
        )


class WikiCondition(parser.WikiCondition):
    COPY_KEYS = (
        "skill_screenshot",
        "skill_screenshot_file",
    )

    NAME = "Skill"
    INDENT = 40
    ADD_INCLUDE = False


class SkillParserShared(parser.BaseParser):
    _files = [
        # pretty much chain loads everything we need
        "ActiveSkills.datc64",
        "GrantedEffects.datc64",
        "GrantedEffectsPerLevel.datc64",
        "GrantedEffectQualityStats.datc64",
        "GrantedEffectStatSetsPerLevel.datc64",
        "GrantedEffectStatSets.datc64",
    ]

    # Fields to copy from GrantedEffectsPerLevel.dat64
    _GEPL_COPY = (
        "Level",
        "CostMultiplier",
        "CostAmounts",
        "VaalSouls",
        "VaalStoredUses",
        "SoulGainPreventionDuration",
        "Cooldown",
        "StoredUses",
        "AttackSpeedMultiplier",
        "Reservation",
        "AttackTime",
    )

    # Fields to copy from GrantedEffectStatSetsPerLevel.dat64
    _GESSPL_COPY = (
        "SpellCritChance",
        "AttackCritChance",
        "BaseMultiplier",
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
            "Reservation",
            {
                "template": "spirit_reservation_flat",
                "default": 0,
                "condition": lambda v: v,
                "format": lambda v: "{0:n}".format(v),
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

    # PoE2's GemEffects has one GrantedEffect plus a list of
    # AdditionalGrantedEffects. The PoE1 columns GrantedEffect2 and the
    # *Hardmode variants do not exist there, and building an index on them
    # raised KeyError in every skill export.
    _GEM_EFFECT_COLUMNS = [
        "GrantedEffect",
        "AdditionalGrantedEffects",
    ]
    _GEM_EFFECT_LIST_COLUMNS = {"AdditionalGrantedEffects"}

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

    def _quality_text(self, tf, stats, permille):
        """Text for 1-20% quality, and the amounts of quality at which the effect goes up by 1."""
        stat_ids = [stat["Id"] for stat in stats]

        abs_stats = [abs(v) for v in permille]
        lowest = max(50, min(1000, min(abs_stats)))
        breakpoints = [str(v) for v in sorted(set(1000 / v for v in abs_stats if v and v < 1000))]

        bp_tr = tf.get_translation(
            tags=stat_ids,
            values=[v / lowest for v in permille],
            full_result=True,
            lang=config.get_option("language"),
            restriction="gem_quality",
        )
        q40_tr = tf.get_translation(
            tags=stat_ids,
            values=[v / 25 for v in permille],
            full_result=True,
            lang=config.get_option("language"),
            restriction="gem_quality",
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
                    v = permille[stat_ids.index(stat_id)]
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

        return parser.process_keywords(self._format_lines(lines)), breakpoints

    def _alt_quality_text(self, gra_eff):
        """Text of the second quality effect, which needs Advanced Thaumaturgy (Gemling)."""
        for row in self.rr["GrantedEffectQualityStats.dat64"]:
            if row["GrantedEffect"] == gra_eff:
                break
        else:
            return None
        if not row["AltStats"]:
            return None

        files = []
        if gra_eff["ActiveSkill"]:
            path = gra_eff["ActiveSkill"]["StatDescription"]
            files.append(path)
            # Some effects are only described in the file of the tab they apply to
            if path.endswith("/statset_0.csd"):
                for i in range(1, len(gra_eff["AdditionalStatSets"]) + 1):
                    files.append(path[: -len("statset_0.csd")] + f"statset_{i}.csd")
        files.append("gem_stat_descriptions.csd")

        for path in files:
            try:
                tf = self.tc[path]
            except FileNotFoundError:
                continue
            text, _ = self._quality_text(tf, row["AltStats"], row["AltStatValuesPermille"])
            if text:
                return text

        warnings.warn(f"Missing text for the Advanced Thaumaturgy quality of {gra_eff['Id']}")
        return None

    def _minion_damage_values(self, row, minion_level):
        """
        Values of the FloatStats of a GrantedEffectStatSetsPerLevel row for a minion of this level.

        BaseResolvedValues can't be used for the skills of minions, because those are only for the
        ActorLevel of the row.
        """
        stat_set = row["StatSet"]
        constant = self.rr["GameConstants.dat64"].index["Id"]["SkillDamageBaseEffectiveness"]
        damage = (
            constant["Value"]
            / constant["Divisor"]
            * stat_set["BaseEffectiveness"]
            * (1 + stat_set["IncrementalEffectiveness"] * (minion_level - 1))
            * (1 + stat_set["DamageIncrementalEffectiveness"]) ** (minion_level - 1)
        )
        return [round(damage * value) for value in row["FloatStatsValues"]]

    def _minion_additional_values(self, row, minion_level):
        """AdditionalStatsValues of a GrantedEffectStatSetsPerLevel row for a minion of this level."""
        values = row["AdditionalStatsValues"]
        # StatInterpolations has the FloatStats first
        interpolations = row["StatInterpolations"][len(row["FloatStats"]) :]
        if 2 not in interpolations:
            return values

        for next_row in self.rr["GrantedEffectStatSetsPerLevel.dat64"]:
            if (
                next_row["StatSet"] == row["StatSet"]
                and next_row["GemLevel"] == row["GemLevel"] + 1
            ):
                break
        else:
            return values

        # 2 means that the value goes up evenly until the level of the next row
        progress = (minion_level - row["ActorLevel"]) / (next_row["ActorLevel"] - row["ActorLevel"])
        return [
            round(value + (next_value - value) * progress) if interpolation == 2 else value
            for value, next_value, interpolation in zip(
                values, next_row["AdditionalStatsValues"], interpolations
            )
        ]

    def _get_level_stats(self, row, minion_level=None):
        """Ids and values of the stats of a GrantedEffectStatSetsPerLevel row."""
        if minion_level is None:
            values = row["BaseResolvedValues"]
            additional_values = row["AdditionalStatsValues"]
        else:
            values = self._minion_damage_values(row, minion_level)
            additional_values = self._minion_additional_values(row, minion_level)
        # There can be more stats than values
        stats = [stat["Id"] for stat, _ in zip(row["FloatStats"], values)]
        stats += [stat["Id"] for stat in row["AdditionalStats"]]
        return stats, values + additional_values

    def _skill(
        self,
        gra_eff,
        infobox: OrderedDict,
        parsed_args,
        max_level=None,
        msg_name=None,
        skill_gem=None,
        stat_set=None,
        minion_levels=None,
        command=None,
    ):
        """
        By default the first stat set of the skill is exported, with its icon.
        Pass stat_set to export another one. It also gets the stats of the first one, except for
        its IgnoredStats. Stats that are in both are added together.
        For the skill of a minion, pass the level of the minion at each gem level as minion_levels.
        If the player uses that skill through a command, pass it as command to export its id and cost.
        """
        if msg_name is None:
            msg_name = gra_eff["Id"]

        main_stat_set = stat_set is None
        if main_stat_set:
            stat_set = gra_eff["StatSet"]

        gra_eff_per_lvl = []
        for row in self.rr["GrantedEffectsPerLevel.dat64"]:
            if row["GrantedEffect"] == gra_eff:
                gra_eff_per_lvl.append(row)

        gra_eff_stats_pl = []
        for row in self.rr["GrantedEffectStatSetsPerLevel.dat64"]:
            if row["StatSet"] == stat_set:
                gra_eff_stats_pl.append(row)

        inherits_stats = stat_set != gra_eff["StatSet"]
        inherited_per_lvl = {}
        if inherits_stats:
            for row in self.rr["GrantedEffectStatSetsPerLevel.dat64"]:
                if row["StatSet"] == gra_eff["StatSet"]:
                    inherited_per_lvl[row["GemLevel"]] = row

        if (not gra_eff_per_lvl) and (not gra_eff_stats_pl):
            console('No level progression found for "%s". Skipping.' % msg_name, msg=Msg.error)
            return

        gra_eff_per_lvl.sort(key=lambda x: x["Level"])
        gra_eff_stats_pl.sort(key=lambda x: x["GemLevel"])

        if minion_levels:
            # Minions use the last row that isn't above their level
            gra_eff_per_lvl, gra_eff_stats_pl = (
                [[row for row in rows if row["ActorLevel"] <= level][-1] for level in minion_levels]
                for rows in (gra_eff_per_lvl, gra_eff_stats_pl)
            )

        command_per_lvl = []
        if command:
            for row in self.rr["GrantedEffectsPerLevel.dat64"]:
                if row["GrantedEffect"] == command:
                    command_per_lvl.append(row)
            command_per_lvl.sort(key=lambda x: x["Level"])

        act_skill = gra_eff["ActiveSkill"]
        if act_skill:
            tf = self.tc[act_skill["StatDescription"]]

            if main_stat_set and parsed_args.store_images and act_skill["Icon_DDSFile"]:
                file_path = act_skill["Icon_DDSFile"]
                file_path_4k = posixpath.join(
                    posixpath.dirname(file_path), "4k", posixpath.basename(file_path)
                )
                try:
                    data = self.file_system.get_file(file_path_4k)
                except FileNotFoundError:
                    data = self.file_system.get_file(file_path)

                self._write_dds(
                    data=data,
                    out_path=os.path.join(self._img_path, "%s skill icon.dds" % msg_name),
                    parsed_args=parsed_args,
                )
        else:
            tf = self.tc["gem_stat_descriptions.csd"]

        # Later stat sets (the tabs in the gem tooltip) have their own descriptions next to the
        # first one's, such as Earthquake's "Aftershock radius" instead of "Impact radius"
        if act_skill and inherits_stats:
            path = act_skill["StatDescription"]
            sets = [gra_eff["StatSet"], *gra_eff["AdditionalStatSets"]]
            if path.endswith("/statset_0.csd") and stat_set in sets:
                path = path[: -len("statset_0.csd")] + f"statset_{sets.index(stat_set)}.csd"
                try:
                    tf = self.tc[path]
                except FileNotFoundError:
                    pass

        # Without PrimaryStatSetStats the set still adds to the first one's values, but the game
        # only shows lines for the set's own stats
        own_stats = None
        if inherits_stats and stat_set["Label"] and not stat_set["Label"]["PrimaryStatSetStats"]:
            own_stats = {s["Id"] for s in stat_set["ConstantStats"]}
            own_stats.update(s["Id"] for s in stat_set["ImplicitStats"])
            for row in gra_eff_stats_pl:
                for column in ("AdditionalStats", "FloatStats", "AdditionalFlags"):
                    own_stats.update(s["Id"] for s in row[column])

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
        ignored_stats = set()
        if inherits_stats:
            ignored_stats = {stat["Id"] for stat in stat_set["IgnoredStats"]}
            base = gra_eff["StatSet"]
            const = OrderedDict(zip(const_stats, const_stat_vals))
            for stat, value in zip(base["ConstantStats"], base["ConstantStatsValues"]):
                if stat["Id"] not in ignored_stats:
                    const[stat["Id"]] = const.get(stat["Id"], 0) + value
            # The stat sets can cancel each other out
            const = OrderedDict((stat, value) for stat, value in const.items() if value)
            const_stats = list(const)
            const_stat_vals = list(const.values())
            for stat in base["ImplicitStats"]:
                if stat["Id"] not in ignored_stats and stat["Id"] not in impl_stats:
                    impl_stats.append(stat["Id"])
        impl_stat_vals = [1 for i in range(len(impl_stats))]

        per_level_stats = set()

        # Copy per-level stats into level_data
        # Support gems have one level in the game, but some carry rows for 20 levels
        if max_level is not None:
            gra_eff_stats_pl = gra_eff_stats_pl[:max_level]
        for i, lvl_stats in enumerate(gra_eff_stats_pl):
            data = defaultdict(lambda: None)
            minion_level = minion_levels[i] if minion_levels else None
            if len(gra_eff_per_lvl) > i:
                lvl_effects = gra_eff_per_lvl[i]
            else:
                lvl_effects = None
                warnings.warn(
                    f'GrantedEffectsPerLevel is missing level {lvl_stats["GemLevel"]} which'
                    " GrantedEffectStatSetsPerLevel has."
                )

            if (
                lvl_effects is not None
                and not minion_levels
                and lvl_effects["Level"] != lvl_stats["GemLevel"]
            ):
                lvl_effects = None
                warnings.warn(
                    f'GrantedEffectsPerLevel is missing level {lvl_stats["GemLevel"]} which'
                    " GrantedEffectStatSetsPerLevel has."
                )

            stats, stat_values = self._get_level_stats(lvl_stats, minion_level)
            if lvl_stats["GemLevel"] in inherited_per_lvl:
                for stat, value in zip(
                    *self._get_level_stats(inherited_per_lvl[lvl_stats["GemLevel"]], minion_level)
                ):
                    if stat not in ignored_stats:
                        stats.append(stat)
                        stat_values.append(value)
            values = defaultdict(lambda: 0)
            for k, v in zip(
                stats + const_stats + impl_stats,
                stat_values + const_stat_vals + impl_stat_vals,
            ):
                values[k] = values[k] + v
            # A stat can be in both stat sets
            stats = list(OrderedDict.fromkeys(stats))
            if inherits_stats:
                per_level_stats.update(stats)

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

            if lvl_effects is not None:
                for column in self._GEPL_COPY:
                    data[column] = lvl_effects[column]
            if minion_levels:
                data["Level"] = i + 1
            if command:
                data["CostAmounts"] = command_per_lvl[i]["CostAmounts"]

            for column in self._GESSPL_COPY:
                data[column] = lvl_stats[column]

            level_data.append(data)

        max_level = len(level_data) if max_level is None else min(max_level, len(level_data))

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
            [
                stat
                for stat in const_stats + impl_stats
                # The constants of stats that also have values per level are already in those
                if stat not in dynamic["stat_keys"] and stat not in per_level_stats
            ],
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

        # From ActiveSkills.dat64
        if act_skill:
            if act_skill["Description"]:
                infobox["gem_description"] = parser.process_keywords(
                    "<br>".join(act_skill["Description"].splitlines())
                )
            # Commands of minions only have a "Command: {0}" pattern as their name
            if act_skill["DisplayedName"] and "{0}" not in act_skill["DisplayedName"]:
                # "Mana Flare (<<support_context_spell>>)" is "Mana Flare (Spell)"
                infobox["active_skill_name"] = re.sub(
                    r"\s*\(<<support_context_(\w+)>>\)",
                    lambda match: f" ({match[1].title()})",
                    act_skill["DisplayedName"],
                )
            if act_skill["WeaponRequirements"]:
                wieldable_classes = act_skill["WeaponRequirements"]["WieldableClasses"]
                infobox["item_class_id_restriction"] = ", ".join(
                    [wc["ItemClass"]["Id"] for wc in wieldable_classes]
                )

                # Text displayed in gem
                reqiured_eq = ""
                if act_skill["WeaponRequirements"]["String"]:
                    reqiured_eq = act_skill["WeaponRequirements"]["String"]["Text"]
                else:
                    wieldable = []
                    for wc in wieldable_classes:
                        if wc["ItemClass"]["ItemClassCategory"]:
                            wieldable.append(wc["ItemClass"]["ItemClassCategory"]["Text"])
                        else:
                            break
                    reqiured_eq = ", ".join(wieldable)

                infobox["equipment_requirement"] = parser.process_keywords(reqiured_eq)

        # From GrantedEffects.dat64
        infobox["skill_id"] = (command or gra_eff)["Id"]

        if gra_eff["IsSupport"]:
            infobox["is_support"] = True
        else:
            infobox["cast_time"] = gra_eff["CastTime"] / 1000

        cost_types = (command or gra_eff)["CostTypes"]
        if len(cost_types) > 0:
            infobox["static_cost_types"] = ",".join(ct["Id"] for ct in cost_types)
            # cost_types are static so no need for 'static_'?
            # infobox["cost_types"] = ",".join(ct["Id"] for ct in gra_eff["CostTypes"])

        if max_level > 1:
            infobox["max_level"] = max_level

        #
        # Quality stats
        #
        qual_stats = []
        for row in self.rr["GrantedEffectQualityStats.dat64"]:
            if row["GrantedEffectsKey"] == gra_eff:
                qual_stats.append(row)

        for row in qual_stats:
            prefix = "quality_type1_"

            text, breakpoints = self._quality_text(tf, row["StatsKeys"], row["StatsValuesPermille"])
            if command and row["ApplyToStatSets"]:
                # Each tab can have its own text, such as "rune duration" and "tornado duration"
                path = act_skill["StatDescription"]
                texts = [
                    self._quality_text(
                        self.tc[path.replace("statset_0", f"statset_{i}")],
                        row["StatsKeys"],
                        row["StatsValuesPermille"],
                    )[0]
                    for i in row["ApplyToStatSets"]
                ]
                text = "<br>".join(OrderedDict.fromkeys(texts))
            infobox[prefix + "stat_text"] = text
            if breakpoints:
                infobox[prefix + "breakpoints"] = ",".join(breakpoints)

            self._write_stats(
                infobox,
                zip([stat["Id"] for stat in row["StatsKeys"]], row["StatsValuesPermille"]),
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
            if command and column == "CostAmounts":
                raw_value = level_data[0][column]
            elif column in gra_eff_per_lvl[0].keys():
                raw_value = gra_eff_per_lvl[0][column]
            elif column in gra_eff_stats_pl[0].keys():
                raw_value = gra_eff_stats_pl[0][column]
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
                line_stats = sdict["stats"]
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
                        f'{msg_name} - Neither min or max level value available for "{key}".'
                        " Investigate.",
                        msg=Msg.warning,
                    )
                    continue

                tr_values = []
                for j, value in enumerate(stat_dict["values"]):
                    tr_values.append((value, stat_dict_max["values"][j]))

                line_stats = stat_ids
                # Should only be one
                line = tf.get_translation(stat_ids, tr_values, lang=config.get_option("language"))
                line = line[0] if line else ""

            if line and own_stats is not None and own_stats.isdisjoint(line_stats):
                line = None
            if line:
                lines.append(line)

        # A stat can be in two translation lines, such as a buff duration; write it once
        self._write_stats(infobox, OrderedDict(zip(stats, values)).items(), "static_")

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
            # Break for now (only up to lvl 20) TODO: Remove
            if i == 20:
                break
            prefix = "level%s" % (i + 1)
            infobox[prefix] = row["Level"]
            prefix += "_"

            # Level and attribute requirements
            # Only skill gems have level and attribute requirements; monster
            # and item skills have no SkillGems row.
            if not gra_eff["IsSupport"] and skill_gem:
                if "ItemExperienceType" not in self.rr["ItemExperiencePerLevel.dat64"].index:
                    self.rr["ItemExperiencePerLevel.dat64"].build_index("ItemExperienceType")

                try:
                    req_levels = self.rr["ItemExperiencePerLevel.dat64"].index[
                        "ItemExperienceType"
                    ][skill_gem["ItemExperienceType"]]
                except KeyError:
                    return True

                # Skills triggered by support gems can have more levels than the gem
                has_req_level = i < len(req_levels)
                if has_req_level:
                    infobox[prefix + "level_requirement"] = req_levels[i]["Level"]

                # attributes
                if skill_gem and has_req_level:
                    attr_map = {
                        "Str": "strength_requirement",
                        "Int": "intelligence_requirement",
                        "Dex": "dexterity_requirement",
                    }
                    for attr in ("Str", "Dex", "Int"):
                        if skill_gem[attr]:
                            infobox[prefix + attr_map[attr]] = gem_stat_requirement(
                                req_levels[i]["Level"], skill_gem[attr]
                            )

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


class SkillParser(SkillParserShared):
    def by_id(self, parsed_args):
        return self.export(
            parsed_args,
            self._column_index_filter(
                dat_file_name="GrantedEffects.dat64",
                column_id="Id",
                arg_list=parsed_args.skill_id,
            ),
        )

    def by_rowid(self, parsed_args):
        return self.export(
            parsed_args,
            self.rr["GrantedEffects.dat64"][parsed_args.start : parsed_args.end],
        )

    def by_name(self, parsed_args):
        return self.export(
            parsed_args,
            self._effects_from_named_skills(
                self._column_index_filter(
                    dat_file_name="ActiveSkills.dat64",
                    column_id="DisplayedName",
                    arg_list=parsed_args.name,
                )
                if parsed_args.name
                else self.rr["ActiveSkills.dat64"]
            ),
        )

    def by_gem(self, parsed_args):
        parsed_args.allow_skill_gems = True
        return self.export(
            parsed_args,
            self._effects_from_gems(
                self._gem_effects_by_name(parsed_args.name)
                if parsed_args.name
                else self.rr["GemEffects.dat64"]
            ),
        )

    def _effects_from_named_skills(self, active_skills):
        gra_eff = OrderedDict()
        self.rr["GrantedEffects.dat64"].build_index("ActiveSkill")
        for skill in active_skills:
            if skill["DisplayedName"]:
                for effect in self.rr["GrantedEffects.dat64"].index["ActiveSkill"][skill]:
                    gra_eff[effect["Id"]] = effect
        return gra_eff.values()

    def _gem_effects_by_name(self, names):
        """
        Find GemEffects rows for the names given on the command line.

        The help text promises the in-game name, but GemEffects.Id is an
        internal id, so match the Id, the GemEffects Name, or the name of a
        skill gem item (SkillGems -> BaseItemType -> Name) and use that
        gem's GemEffects.
        """
        found = OrderedDict()
        missing = []
        for name in names:
            rows = [gem for gem in self.rr["GemEffects.dat64"] if name in (gem["Id"], gem["Name"])]
            if not rows:
                for skill_gem in self.rr["SkillGems.dat64"]:
                    base_item = skill_gem["BaseItemType"]
                    if base_item and base_item["Name"] == name:
                        rows.extend(skill_gem["GemEffects"] or [])
            if rows:
                for gem in rows:
                    found[gem.rowid] = gem
            else:
                missing.append(name)
        if missing:
            console(
                "Several arguments have not been found:\n%s" % "\n".join(missing),
                msg=Msg.warning,
            )
        return list(found.values())

    def _effects_from_gems(self, gem_effects):
        gra_eff = OrderedDict()
        for gem in gem_effects:
            for key in self._GEM_EFFECT_COLUMNS:
                value = gem[key]
                if not value:
                    continue
                effects = value if key in self._GEM_EFFECT_LIST_COLUMNS else [value]
                for effect in effects:
                    if effect:
                        gra_eff[effect["Id"]] = effect
        return list(gra_eff.values())

    def export(self, parsed_args, skills):
        self._image_init(parsed_args=parsed_args)
        console("Found %s skills, parsing..." % len(skills))
        for key in self._GEM_EFFECT_COLUMNS:
            self.rr["GemEffects.dat64"].build_index(key)
        self.rr["SkillGems.dat64"].build_index("GemEffects")
        self.rr["ItemExperiencePerLevel.dat64"].build_index("ItemExperienceType")
        r = ExporterResult()
        for skill in skills:
            data = OrderedDict()
            max_level = None
            gem_effect = next(
                (
                    next(iter(self.rr["GemEffects.dat64"].index[key][skill]))
                    for key in self._GEM_EFFECT_COLUMNS
                    if skill in self.rr["GemEffects.dat64"].index[key]
                ),
                None,
            )
            skill_gem = (
                next(iter(self.rr["SkillGems.dat64"].index["GemEffects"][gem_effect]), None)
                if gem_effect
                else None
            )
            if gem_effect and gem_effect["SupportText"]:
                data["gem_description"] = parser.process_keywords(
                    "<br>".join(gem_effect["SupportText"].splitlines())
                )
            if skill_gem:
                if not parsed_args.allow_skill_gems:
                    console(
                        f"Skipping skill gem skill \"{skill['Id']}\" at row {skill.rowid}",
                        msg=Msg.warning,
                    )
                    continue
                levels = self.rr["ItemExperiencePerLevel.dat64"].index["ItemExperienceType"][
                    skill_gem["ExperienceProgression"]
                ]
                max_level = len(levels) if levels else 1

            try:
                self._skill(
                    gra_eff=skill,
                    infobox=data,
                    parsed_args=parsed_args,
                    max_level=max_level,
                    skill_gem=skill_gem,
                )
            except Exception:
                console(
                    f"Error when parsing skill \"{skill['Id']}\" at {skill.rowid}:", msg=Msg.error
                )
                console(traceback.format_exc(), msg=Msg.error)
                # Don't export incomplete data
                continue

            cond = WikiCondition(
                data=data,
                cmdargs=parsed_args,
            )
            if not ("skill_id" in data):
                continue
            r.add_result(
                text=cond,
                out_file="skill_%s.txt" % data["skill_id"],
                wiki_page=[
                    {
                        "page": "Skill:" + self._format_wiki_title(data["skill_id"]),
                        "condition": cond,
                    },
                ],
                wiki_message="Skill updater",
            )

        return r
