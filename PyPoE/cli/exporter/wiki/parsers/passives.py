"""
Overview
===============================================================================

+----------+------------------------------------------------------------------+
| Path     | PyPoE/cli/exporter/wiki/parsers/passives.py                      |
+----------+------------------------------------------------------------------+
| Version  | 1.0.0a0                                                          |
+----------+------------------------------------------------------------------+
| Revision | $Id$                  |
+----------+------------------------------------------------------------------+
| Author   | Omega_K2                                                         |
+----------+------------------------------------------------------------------+

Description
===============================================================================



Agreement
===============================================================================

See PyPoE/LICENSE

Documentation
===============================================================================

Public API
-------------------------------------------------------------------------------

Internal API
-------------------------------------------------------------------------------
"""

# =============================================================================
# Imports
# =============================================================================

import os.path

# Python
import posixpath
import re
import warnings
from functools import partialmethod

# self
from PyPoE.cli.core import Msg, console
from PyPoE.cli.exporter.wiki import parser
from PyPoE.cli.exporter.wiki.handler import ExporterHandler, ExporterResult
from PyPoE.poe import poe1constants as constants
from PyPoE.poe.file.psg import PSGFile
from PyPoE.poe.file.translations import MissingIdentifierWarning

# 3rd-party


# =============================================================================
# Globals
# =============================================================================

__all__ = []

# =============================================================================
# Classes
# =============================================================================


class WikiCondition(parser.WikiCondition):
    NAME = "Passive skill"
    INDENT = 30


def normalize(id):
    if id < 0 or id > 2**16:
        raise ValueError(f"id {id} not normal")
    return id


class PassiveSkillCommandHandler(ExporterHandler):
    def __init__(self, sub_parser):
        self.parser = sub_parser.add_parser("passive", help="Export passive skills data")
        self.parser.set_defaults(func=lambda args: self.parser.print_help())
        core_sub = self.parser.add_subparsers()

        # Passives
        passive_parser = core_sub.add_parser("passive", help="Regular passive skills")
        passive_parser.set_defaults(func=lambda args: passive_parser.print_help())
        passive_sub = passive_parser.add_subparsers()
        self.add_default_subparser_filters(
            sub_parser=passive_sub, cls=PassiveSkillParser, mode="passive"
        )

        passive_filter_parser = passive_sub.add_parser(
            "filter", help="Extract passive skills using filters"
        )
        self.add_default_parsers(
            parser=passive_filter_parser,
            cls=PassiveSkillParser,
            func=PassiveSkillParser.by_filter,
            mode="passive",
        )
        self.add_filter_parsers(passive_filter_parser, mode="passive")

        # Alternate Passives
        alternate_parser = core_sub.add_parser("alternate", help="Alternate passive skills")
        alternate_parser.set_defaults(func=lambda args: alternate_parser.print_help())
        alternate_sub = alternate_parser.add_subparsers()
        self.add_default_subparser_filters(
            sub_parser=alternate_sub, cls=AlternatePassiveSkillParser, mode="alternate"
        )

        alternate_filter_parser = alternate_sub.add_parser(
            "filter", help="Extract passive skills using filters"
        )
        self.add_default_parsers(
            parser=alternate_filter_parser,
            cls=AlternatePassiveSkillParser,
            func=AlternatePassiveSkillParser.by_filter,
            mode="alternate",
        )
        self.add_filter_parsers(alternate_filter_parser, mode="alternate")

    def add_default_parsers(self, *args, mode=None, **kwargs):
        super().add_default_parsers(*args, **kwargs)
        parser = kwargs["parser"]
        self.add_format_argument(parser)
        self.add_image_arguments(parser)

    def add_filter_parsers(self, parser, mode=None):
        parser.add_argument(
            "-ft-n",
            "--filter-name",
            help="Filter by passive skill name using a regular expression",
            dest="re_name",
        )
        parser.add_argument(
            "-ft-id",
            "--filter-id",
            help="Filter by passive skill ID using a regular expression",
            dest="re_id",
        )

        if mode == "passive":
            parser.add_argument(
                "--passive-type",
                dest="passive_type",
                help="Filter by passive skill type",
                choices=[k.name for k in constants.PASSIVE_SKILL_TYPES],
            )


class BasePassiveSkillParser(parser.BaseParser):
    _TC_KWARGS = {
        "merge_with_custom_file": True,
    }

    _passive_column_index_filter = partialmethod(
        parser.BaseParser._column_index_filter,
        error_msg="Several passives have not been found:\n%s",
    )

    def _build_psg(self, psg_filename):
        psg = PSGFile()
        psg.read(
            file_path_or_raw=self.file_system.get_file(psg_filename),
        )
        node_index = {}
        for group in psg.groups:
            for node in group.nodes:
                node_index[normalize(node.passive_skill)] = node
        # Connections are one-way, make them two way
        for psg_id, node in node_index.items():
            for other_psg in node.connections:
                if other_psg in node_index:
                    if psg_id not in node_index[other_psg].connections:
                        node_index[normalize(other_psg)].connections.append(psg_id)
                else:
                    console(f"Missing connection {other_psg} for {psg_id}")
        return node_index

    def _handle_icon(self, infobox, passive):
        file_path = passive["Icon_DDSFile"]
        if not file_path:
            warnings.warn(f"Icon path file not found for {passive['Id']}: {passive['Name']}")
            return

        infobox["icon"] = posixpath.basename(file_path).replace(".dds", "")
        if file_path.startswith("Art/2DArt/SkillIcons/passives/"):
            parts = file_path.split("/")
            if parts[-2] != "passives":
                infobox["icon"] = "%s (%s)" % (infobox["icon"], parts[-2])

        # Extract icons if specified
        if self.parsed_args.store_images:
            icon = self.file_system.get_file(file_path)
            self._write_dds(
                data=icon,
                out_path=os.path.join(
                    self._img_path, "%s passive skill icon.dds" % infobox["icon"]
                ),
                parsed_args=self.parsed_args,
            )

    def _get_stats(self, stats, values, passive=None, translation_file=None):
        if translation_file is None:
            if passive is None:
                raise ValueError(
                    "Cannot automatically determine translation file if passive is not set"
                )
            else:
                translation_file = get_translation_file(passive)

        result = self.tc[translation_file].get_translation(
            stats,
            values,
            full_result=True,
            lang=self.lang,
        )
        out = []

        for i, line in enumerate(result.lines):
            if line:
                # Append "(Hidden)" to custom hidden stats
                if "custom_hidden" in result.extra_strings[i]:
                    line = self._format_custom_hidden(line)

                out.append(parser.make_inter_wiki_links(parser.process_keywords(line)))

        # Warn about missing translations
        if result.missing_ids:
            warnings.warn(
                f'Passive skill {passive["Id"] if passive is not None else "??"}: Missing translations for IDs'
                f" {result.missing_ids} and values {result.missing_values}",
                MissingIdentifierWarning,
            )

        finalout = []
        for line in out:
            if "\n" in line:
                # By request differentiate between breaks from the source file
                # and different stats
                finalout.append("<br>".join(line.split("\n")))
            else:
                finalout.append(line)

        return finalout

    def by_id(self, parsed_args):
        return self._export(
            parsed_args,
            self._passive_column_index_filter(
                dat_file_name=self._PASSIVES_FILE_NAME, column_id="Id", arg_list=parsed_args.id
            ),
        )

    def by_name(self, parsed_args):
        return self._export(
            parsed_args,
            self._passive_column_index_filter(
                dat_file_name=self._PASSIVES_FILE_NAME, column_id="Name", arg_list=parsed_args.name
            ),
        )

    def by_rowid(self, parsed_args):
        return self._export(
            parsed_args,
            self.rr[self._PASSIVES_FILE_NAME][parsed_args.start : parsed_args.end],
        )

    def by_filter(self, parsed_args):
        if parsed_args.re_name:
            parsed_args.re_name = re.compile(parsed_args.re_name, flags=re.UNICODE)
        if parsed_args.re_id:
            parsed_args.re_id = re.compile(parsed_args.re_id, flags=re.UNICODE)

        filters = []
        if "passive_type" in parsed_args and parsed_args.passive_type:
            filters.append(
                {
                    "column": "SkillType",
                    "comp": getattr(constants.PASSIVE_SKILL_TYPES, parsed_args.passive_type),
                    "func": lambda m, c: m == c,
                }
            )

        passives = []
        for passive in self.rr[self._PASSIVES_FILE_NAME]:
            if parsed_args.re_name and not parsed_args.re_name.search(passive["Name"]):
                continue
            if parsed_args.re_id and not parsed_args.re_id.search(passive["Id"]):
                continue
            for f in filters:
                if not f["func"](passive[f["column"]], f["comp"]):
                    break
            else:
                passives.append(passive)

        return self._export(parsed_args, passives)


class PassiveSkillParser(BasePassiveSkillParser):
    _PASSIVES_FILE_NAME = "PassiveSkills.datc64"
    _files = [
        _PASSIVES_FILE_NAME,
    ]

    _COPY_KEYS = (
        (
            "Id",
            {
                "template": "id",
            },
        ),
        (
            "Name",
            {
                "template": "name",
                "condition": lambda v: v,
            },
        ),
        (
            "FlavourText",
            {
                "template": "flavour_text",
                "condition": lambda v: v,
                "format": lambda v: v.replace("\n", "<br>").replace("\r", ""),
            },
        ),
        (
            "ReminderStrings",
            {
                "template": "reminder_text",
                "condition": lambda v: v,
                "format": lambda v: "<br>".join([x["Text"] for x in v]),
            },
        ),
        (
            "PassiveSkillBuffs",
            {
                "template": "buff_id",
                "condition": lambda v: v,
                "format": lambda v: ",".join([x["BuffDefinitionsKey"]["Id"] for x in v]),
            },
        ),
        (
            "GrantedEffectsPerLevel",
            {
                "template": "granted_effect_id",
                "condition": lambda v: v,
                "format": lambda v: v["GrantedEffect"]["Id"],
            },
        ),
        (
            "GrantedEffectsPerLevel",
            {
                "template": "granted_effect_level",
                "condition": lambda v: v,
                "format": lambda v: v["Level"],
            },
        ),
        (
            "SkillPointsGranted",
            {
                "template": "skill_points",
                "condition": lambda v: v > 0,
            },
        ),
        (
            "AscendancyKey",
            {
                "template": "ascendancy_class",
                "condition": lambda v: v,
                "format": lambda v: v["Name"],
            },
        ),
        (
            "IsKeystone",
            {
                "template": "is_keystone",
                "condition": lambda v: v,
            },
        ),
        (
            "IsNotable",
            {
                "template": "is_notable",
                "condition": lambda v: v,
            },
        ),
        (
            "IsMultipleChoice",
            {
                "template": "is_multiple_choice",
                "condition": lambda v: v,
            },
        ),
        (
            "IsMultipleChoiceOption",
            {
                "template": "is_multiple_choice_option",
                "condition": lambda v: v,
            },
        ),
        (
            "IsJustIcon",
            {
                "template": "is_icon_only",
                "condition": lambda v: v,
            },
        ),
        (
            "IsJewelSocket",
            {
                "template": "is_jewel_socket",
                "condition": lambda v: v,
            },
        ),
        (
            "IsAscendancyStartingNode",
            {
                "template": "is_ascendancy_starting_node",
                "condition": lambda v: v,
            },
        ),
        (
            "IsAnointmentOnly",
            {
                "template": "is_anointment_only",
                "condition": lambda v: v,
            },
        ),
        # Used for cluster jewel nodes and bloodline ascendancy nodes
        (
            "IsExpansion",
            {
                "template": "is_expansion",
                "condition": lambda v: v,
            },
        ),
        (
            "MasteryGroup",
            {
                "template": "mastery",
                "condition": lambda v: v,
                "format": lambda v: v["Id"],
            },
        ),
        (
            "IsAtlasWormhole",
            {
                "template": "is_atlas_wormhole",
                "condition": lambda v: v,
            },
        ),
        (
            "DescendancyKey",
            {
                "template": "descendancy_class",
                "condition": lambda v: v,
                "format": lambda v: v["Name"],
            },
        ),
        (
            "BrequelSubTree",
            {
                "template": "genesis_branch",
                "condition": lambda v: v,
                "format": lambda v: v["Id"],
            },
        ),
        (
            "IsBrequelStartingNode",
            {
                "template": "is_genesis_starting_node",
                "condition": lambda v: v,
            },
        ),
        (
            "IsBrequelWomb",
            {
                "template": "is_genesis_womb",
                "condition": lambda v: v,
            },
        ),
    )

    _COPY_KEYS_HARDMODE = (
        (
            "HasHardmodeAlternate",
            {
                "template": "has_ruthless_alternate",
                "condition": lambda v: v,
            },
        ),
        (
            "NameHardmode",
            {
                "template": "ruthless_name",
                "condition": lambda v: v,
            },
        ),
        (
            "GrantedEffectsPerLevelHardmode",
            {
                "template": "ruthless_granted_effect_id",
                "condition": lambda v: v,
                "format": lambda v: v["GrantedEffect"]["Id"],
            },
        ),
        (
            "GrantedEffectsPerLevelHardmode",
            {
                "template": "ruthless_granted_effect_level",
                "condition": lambda v: v,
                "format": lambda v: v["Level"],
            },
        ),
        (
            "SkillPointsGrantedHardmode",
            {
                "template": "ruthless_skill_points",
                "condition": lambda v: v > 0,
            },
        ),
    )

    _game_mode_map = (
        {
            "stats_zip": "StatsZip",
            "stat_buffs": "PassiveSkillBuffs",
            "granted_effect": "GrantedEffectsPerLevel",
        },
        {
            "prefix": "ruthless_",
            "stats_zip": "StatsHardmodeZip",
            "stat_buffs": "BuffsHardmode",
            "granted_effect": "GrantedEffectsPerLevelHardmode",
        },
    )

    def _export(self, parsed_args, passives):
        r = ExporterResult()

        console("Removing disabled passives...")
        passives = [
            p for p in passives if p["Name"] and not p["Name"].startswith(("[DNT", "[UNUSED"))
        ]
        console("Removing Royale passives...")
        passives = [p for p in passives if not p["Id"].startswith("royale")]
        console("Removing proxy nodes...")
        passives = [p for p in passives if not p["IsProxyPassive"]]
        console("%s passives left for processing." % len(passives))

        if not passives:
            console(
                "No passives found for the specified parameters. Quitting.",
                msg=Msg.warning,
            )
            return r

        console("Accessing additional data...")
        skill_trees = {
            row["Id"]: self._build_psg(row["PassiveSkillGraph"] + ".psg")
            for row in self.rr["PassiveSkillTrees.dat64"]
        }
        self.rr[self._PASSIVES_FILE_NAME].build_index("PassiveSkillGraphId")
        console("Found %s passives, processing..." % len(passives))

        self._image_init(parsed_args)

        for rowid, passive in enumerate(passives, start=1):
            infobox = {}

            # Print out the row number every 100 rows, and every 1/100th of completion,
            # with a minimum increment of 1
            print_increment = max(len(passives) // 100, 1)
            if (rowid % 100 == 0) or (rowid % print_increment == 0):
                console(f"Processing passive {passive['Id']} at {rowid}")

            # Copy over simple fields from the .dat64
            parser.apply_simple_column_map(infobox, self._COPY_KEYS, passive)
            if passive["HasHardmodeAlternate"]:
                parser.apply_simple_column_map(infobox, self._COPY_KEYS_HARDMODE, passive)

            # Flag if it's a special type of passive skill
            skill_type = passive["SkillType"]
            if skill_type == constants.PASSIVE_SKILL_TYPES.ATLAS:
                infobox["is_atlas_passive"] = True
            elif skill_type == constants.PASSIVE_SKILL_TYPES.GENESIS:
                infobox["is_genesis_passive"] = True

            # Multimodal passive skills
            # Version 3.30 added Atlas passive skill nodes with variant options that can be changed at any time
            if passive["VariantType"]:
                variants = []
                if "Type" not in self.rr["PassiveSkillVariants.dat64"].index:
                    self.rr["PassiveSkillVariants.dat64"].build_index("Type")
                for variant in self.rr["PassiveSkillVariants.dat64"].index["Type"][
                    passive["VariantType"]
                ]:
                    variants.append(variant["Variant"]["Id"])
                if variants:
                    infobox["variants"] = ", ".join(variants)

            # Handle icon
            self._handle_icon(infobox, passive)

            # Handle stats
            for game_mode, mode in enumerate(self._game_mode_map, 1):
                if game_mode == 2 and not passive["HasHardmodeAlternate"]:
                    continue
                prefix = mode.get("prefix") or ""
                keys = {
                    "stat_id": f"{prefix}stat%s_id",
                    "stat_value": f"{prefix}stat%s_value",
                    "stat_text": f"{prefix}stat_text",
                    "variant_text": f"{prefix}variant_text",
                }
                stat_text = []

                # Granted effects
                if passive[mode["granted_effect"]]:
                    if "Id" not in self.rr["ClientStrings.dat64"].index:
                        self.rr["ClientStrings.dat64"].build_index("Id")
                    gepl = passive[mode["granted_effect"]]
                    if gepl:
                        lvl = gepl["Level"]
                        ge = gepl["GrantedEffect"]
                        if ge["IsSupport"]:
                            name = ge["SupportName"]
                            cs_id = "ModGrantsSupportEffectWithLevel"
                        else:
                            name = None
                            # Skills that cannot be supported are shown without a level
                            cs_id = (
                                "ModGrantsEffect"
                                if ge["CannotBeSupported"]
                                else "ModGrantsEffectWithLevel"
                            )
                        cs = self.rr["ClientStrings.dat64"].index["Id"][cs_id]["Text"]
                        stat_text.append(cs.format(self._format_skill_link(ge["Id"], name), lvl))

                # Stats
                stat_ids = []
                values = []
                stat_index = 1
                for stat, value in passive[mode["stats_zip"]]:
                    if stat is None:
                        continue
                    stat_ids.append(stat["Id"])
                    infobox[keys["stat_id"] % stat_index] = stat["Id"]
                    values.append(value)
                    infobox[keys["stat_value"] % stat_index] = value
                    stat_index += 1

                stat_text.extend(self._get_stats(stat_ids, values, passive=passive))

                # Get the display text for variants of multimodal passive skills
                if "Variant" not in self.rr["PassiveSkillVariants.dat64"].index:
                    self.rr["PassiveSkillVariants.dat64"].build_index("Variant")
                if passive in self.rr["PassiveSkillVariants.dat64"].index["Variant"]:
                    variant_text = self._get_stats(
                        stat_ids,
                        values,
                        passive=passive,
                        translation_file=get_translation_file(passive, variant=True),
                    )
                    if variant_text:
                        infobox[keys["variant_text"]] = "<br>".join(variant_text)

                # Some passive skills grant aura-like buffs. Their descriptions
                # need to be appended to stat text.
                for buff in passive[mode["stat_buffs"]]:
                    buff_def = buff["BuffDefinitionsKey"]
                    stat_ids = []
                    values = []

                    # These stats are binary flags, so just use 1 for the values
                    if buff_def["GrantedFlags"]:
                        stat_ids.extend([stat["Id"] for stat in buff_def["GrantedFlags"]])
                        values.extend([1 for _ in stat_ids])

                    # The values of these stats are given by the buff template
                    if buff_def["GrantedStats"]:
                        stat_ids.extend([stat["Id"] for stat in buff_def["GrantedStats"]])
                        values.extend(buff["Buff_StatValues"])

                    for stat_id, value in zip(stat_ids, values):
                        infobox[keys["stat_id"] % stat_index] = stat_id
                        infobox[keys["stat_value"] % stat_index] = value
                        stat_index += 1

                    text_temp = self._get_stats(
                        stat_ids,
                        values,
                        translation_file="passive_skill_aura_stat_descriptions.csd",
                    )

                    # Used to replace "nearby" with a template, if the radius is known.
                    # The radius is supposed to be given directly by the stat text, as
                    # of version 3.30. However, there are some remaining instances of
                    # "nearby" on passive skills.
                    if buff["AuraRadius"]:
                        radius = buff["AuraRadius"] / 10
                        pattern = re.compile(r"\[\[Nearby\|?([^]]*)]]")
                        text_temp = [
                            pattern.sub(
                                lambda match: f"{{{{Radius|{match.group(1)}|{radius}m}}}}", t
                            )
                            for t in text_temp
                        ]

                    stat_text.extend(text_temp)

                if stat_text:
                    infobox[keys["stat_text"]] = "<br>".join(stat_text)

            # Handle connections
            tree_count = 0
            for tree, node_index in skill_trees.items():
                node = node_index.get(normalize(passive["PassiveSkillGraphId"]))
                if node and node.connections:
                    tree_count = tree_count + 1
                    infobox["tree%s_id" % tree_count] = tree
                    infobox["tree%s_connections" % tree_count] = ",".join(
                        [
                            self.rr[self._PASSIVES_FILE_NAME].index["PassiveSkillGraphId"][
                                normalize(psg_id)
                            ]["Id"]
                            for psg_id in node.connections
                        ]
                    )
            if infobox.get("tree1_connections"):
                infobox["connections"] = infobox["tree1_connections"]

            cond = WikiCondition(
                data=infobox,
                cmdargs=parsed_args,
            )

            r.add_result(
                text=cond,
                out_file="passive_skill_%s.txt" % infobox["id"],
                wiki_page=[
                    {
                        "page": "Passive Skill:" + self._format_wiki_title(infobox["id"]),
                        "condition": cond,
                    },
                ],
                wiki_message="Passive skill updater",
            )

        return r


class AlternatePassiveSkillParser(BasePassiveSkillParser):
    _PASSIVES_FILE_NAME = "AlternatePassiveSkills.datc64"
    _files = [
        _PASSIVES_FILE_NAME,
    ]

    _COPY_KEYS = (
        (
            "Id",
            {
                "template": "id",
            },
        ),
        (
            "Name",
            {
                "template": "name",
                "condition": lambda v: v,
            },
        ),
        (
            "FlavourText",
            {
                "template": "flavour_text",
                "condition": lambda v: v,
                "format": lambda v: v.replace("\n", "<br>").replace("\r", ""),
            },
        ),
        (
            "AlternateTreeVersionsKey",
            {
                "template": "alternate_tree",
                "condition": lambda v: v,
                "format": lambda v: v["Id"],
            },
        ),
        (
            "RandomMin",
            {
                "template": "random_stats_min",
                "condition": lambda v: v > 0,
            },
        ),
        (
            "RandomMax",
            {
                "template": "random_stats_max",
                "condition": lambda v: v > 0,
            },
        ),
    )

    def _export(self, parsed_args, passives):
        r = ExporterResult()

        if not passives:
            console(
                "No passives found for the specified parameters. Quitting.",
                msg=Msg.warning,
            )
            return r

        console("Found %s passives, processing..." % len(passives))

        self._image_init(parsed_args)

        for passive in passives:
            infobox = {}

            # Copy over simple fields from the .dat64
            parser.apply_simple_column_map(infobox, self._COPY_KEYS, passive)

            # Set passive type flags
            for i in range(len(passive["PassiveType"])):
                if passive["PassiveType"][i] == constants.PASSIVE_SKILL_SIZES.KEYSTONE:
                    infobox["is_keystone"] = True
                elif passive["PassiveType"][i] == constants.PASSIVE_SKILL_SIZES.NOTABLE:
                    infobox["is_notable"] = True

            # Handle icon
            self._handle_icon(infobox, passive)

            # Handle stats
            stat_ids = []
            values = []
            stat_index = 1
            for stat, value in passive["StatsZip"]:
                if stat is None:
                    continue
                stat_ids.append(stat["Id"])
                infobox["stat%s_id" % stat_index] = stat["Id"]
                values.append(value)
                infobox["stat%s_min" % stat_index] = value[0]
                infobox["stat%s_max" % stat_index] = value[1]
                stat_index += 1

            stat_text = self._get_stats(stat_ids, values, passive=passive)
            if stat_text:
                infobox["stat_text"] = "<br>".join(stat_text)

            cond = WikiCondition(
                data=infobox,
                cmdargs=parsed_args,
            )

            r.add_result(
                text=cond,
                out_file="passive_skill_%s.txt" % infobox["id"],
                wiki_page=[
                    {
                        "page": "Passive Skill:" + self._format_wiki_title(infobox["id"]),
                        "condition": cond,
                    },
                ],
                wiki_message="Alternate passive skill updater",
            )

        return r


# =============================================================================
# Functions
# =============================================================================


def get_translation_file(passive, variant=False):
    """
    Determines which translation file should be used based for the passive skill.

    Parameters
    ----------
    passive: The passive skill
    variant: Whether to use multimodal node variant descriptions
    """
    try:
        if passive["SkillType"] == constants.PASSIVE_SKILL_TYPES.ATLAS:
            if variant:
                return "atlas_variant_stat_descriptions.csd"
            return "atlas_stat_descriptions.csd"
    except KeyError:
        pass

    if variant:
        return "passive_skill_variant_stat_descriptions.csd"
    return "passive_skill_stat_descriptions.csd"
