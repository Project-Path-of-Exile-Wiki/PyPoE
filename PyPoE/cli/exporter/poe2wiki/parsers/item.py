"""
Wiki item exporter

Overview
===============================================================================

+----------+------------------------------------------------------------------+
| Path     | PyPoE/cli/exporter/poe2wiki/parsers/item.py                      |
+----------+------------------------------------------------------------------+
| Version  | 1.0.0a0                                                          |
+----------+------------------------------------------------------------------+
| Revision | $Id$                  |
+----------+------------------------------------------------------------------+
| Author   | Omega_K2 /   Project-Path-of-Exile-Wiki                          |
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

import codecs
import math
import os

# Python
import re
import struct
import warnings
from collections import OrderedDict
from dataclasses import dataclass
from functools import partialmethod

import matplotlib.colors
import numpy as np

# 3rd-party
from PIL import Image, ImageOps

# Self
from PyPoE.cli.core import Msg, console
from PyPoE.cli.exporter import config
from PyPoE.cli.exporter.poe2wiki import parser
from PyPoE.cli.exporter.poe2wiki.handler import ExporterHandler, ExporterResult
from PyPoE.cli.exporter.poe2wiki.parsers.skill import SkillParserShared
from PyPoE.poe import poe2constants as constants
from PyPoE.poe.file.dat import DatReader, DatRecord, RelationalReader
from PyPoE.poe.file.it import ITFile

# =============================================================================
# Functions
# =============================================================================


def log_error(msg, func):
    def wrapped(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception:
            warnings.warn(msg, stacklevel=2)
            raise

    return wrapped


@dataclass
class GemShadeConstants:
    hue_factor: float
    sat_factor: float
    val_factor: float
    lum_factor: float


def gemshade_constants_from_hex(hex_text: str):
    buf = codecs.decode(hex_text.replace(" ", ""), "hex")
    return GemShadeConstants(*struct.unpack("<ffff", buf))


def _srgb_to_linear(img):
    return np.piecewise(
        img,
        [img < 0.04045, img >= 0.04045],
        [lambda v: v / 12.92, lambda v: ((v + 0.055) / 1.055) ** 2.4],
    )


def _linear_to_srgb(img):
    return np.piecewise(
        img,
        [img < 0.0031308, img >= 0.0031308],
        [lambda v: v * 12.92, lambda v: 1.055 * v ** (1.0 / 2.4) - 0.055],
    )


def _skip(*_):
    return False


def _type_factory(
    data_file: str,
    data_mapping: tuple[tuple[str, dict], ...],
    index_column="BaseItemType",
    row_index=None,
    function=None,
    fail_condition=False,
    skip_warning=False,
):
    def func(self, infobox, base_item_type, extended_type=None):
        if data_file == "BaseItemTypes.dat64":
            data = base_item_type
        else:
            file: DatReader = self.rr[data_file]
            data_type = extended_type or base_item_type
            idx = data_type[row_index] if row_index else data_type.rowid

            if index_column not in file.index:
                file.build_index(index_column)

            data: DatRecord | list[DatRecord] = []
            try:
                data = file.index[index_column][idx]
            except KeyError:
                pass
            if not data:
                if not skip_warning:
                    warnings.warn(f'Missing {data_file} info for "{base_item_type["Name"]}"')
                return fail_condition
            elif not isinstance(data, DatRecord):
                # Handle missing @unique on schema column
                if len(data) == 1:
                    data = data[0]
                else:
                    raise Exception(f"Multiple matches found for {base_item_type['Id']}")

        parser.apply_simple_column_map(infobox, data_mapping, data)

        if function:
            function(self, infobox, base_item_type, data)

        return True

    return log_error(f"type_factory error for {data_file}", func)


def _simple_conflict_factory(data):
    def _conflict_handler(self, infobox, base_item_type):
        appendix = data.get(base_item_type["Id"])
        if appendix is None:
            return base_item_type["Name"]
        else:
            return base_item_type["Name"] + appendix

    return _conflict_handler


def _colorize_rgba(img, black, white, mid=None, blackpoint=0, whitepoint=255, midpoint=127):
    img_a = img.getchannel("A")
    img_gray = ImageOps.grayscale(img)

    ret = ImageOps.colorize(img_gray, black, white, mid, blackpoint, whitepoint, midpoint)
    ret.putalpha(img_a)
    return ret


# =============================================================================
# Constants
# =============================================================================


SHADE_LUT: dict[(str, int), GemShadeConstants] = {
    ("str", 1): gemshade_constants_from_hex("60 E5 50 BD 6F 12 83 BD 4E 62 90 3E 08 AC 1C 3F"),
    ("str", 2): gemshade_constants_from_hex("60 E5 50 BE B6 F3 7D 3E 33 33 B3 BE BA 49 4C 3F"),
    ("dex", 1): gemshade_constants_from_hex("9A 99 19 BE F4 FD 54 BD D1 22 5B 3E F0 A7 46 3F"),
    ("dex", 2): gemshade_constants_from_hex("B8 1E 85 3E 0A D7 A3 3D 19 04 16 BF 23 DB 39 3F"),
    ("int", 1): gemshade_constants_from_hex("AE 47 E1 BD AE 47 61 BE 0A D7 23 BD 00 00 80 3F"),
    ("int", 2): gemshade_constants_from_hex("8F C2 75 3D 0A D7 23 3D 0A D7 A3 BD 00 00 80 3F"),
}


# =============================================================================
# Classes
# =============================================================================


class WikiCondition(parser.WikiCondition):
    COPY_KEYS = (
        # for skills
        "radius",
        "radius_description",
        "radius_secondary",
        "radius_secondary_description",
        "radius_tertiary",
        "radius_tertiary_description",
        # all items
        "name_list",
        "quality",
        # Icons & Visuals
        "inventory_icon",
        "alternate_art_inventory_icons",
        "frame_type",
        "influences",
        "card_background",
        "skill_icon",
        # Drop restrictions
        "drop_enabled",
        "acquisition_tags",
        "drop_areas",
        "drop_text",
        "drop_monsters",
        "is_drop_restricted",
        "drop_level_maximum",
        "drop_rarities_ids",
        # Item flags
        "is_corrupted",
        "is_mirrored",
        "is_fractured",
        "is_synthesised",
        "is_searing_exarch_item",
        "is_eater_of_worlds_item",
        "is_veiled",
        "is_replica",
        "can_not_be_traded_or_modified",
        "is_sellable",
        "is_in_game",
        "is_unmodifiable",
        "is_account_bound",
        "suppress_improper_modifiers_category",
        "disable_automatic_recipes",
        # Version information
        "release_version",
        "removal_version",
    )
    COPY_MATCH = re.compile(
        r"^(recipe|sell_price|implicit[0-9]+_(?:text|random_list)).*",
        re.UNICODE,
    )

    NAME = "Item"
    INDENT = 40
    ADD_INCLUDE = False


class ItemWikiCondition(WikiCondition):
    NAME = "Item"


class ItemsHandler(ExporterHandler):
    def __init__(self, sub_parser, *args, **kwargs):
        super().__init__(self, sub_parser, *args, **kwargs)
        self.parser = sub_parser.add_parser("items", help="Export items data")
        self.parser.set_defaults(func=lambda args: self.parser.print_help())
        core_sub = self.parser.add_subparsers()

        #
        # Generic base item export
        #
        item_parser = core_sub.add_parser("item", help="Regular item export")
        item_parser.set_defaults(func=lambda args: parser.print_help())
        sub = item_parser.add_subparsers()

        self.add_default_subparser_filters(sub, cls=ItemsParser, type="item")

        item_filter_parser = sub.add_parser(
            "filter",
            help="Extracts all items matching various filters",
        )
        self.add_default_parsers(
            parser=item_filter_parser,
            cls=ItemsParser,
            func=ItemsParser.by_filter,
            type="item",
        )
        item_filter_parser.add_argument(
            "-ft-n",
            "--filter-name",
            help="Filter by item name using regular expression.",
            dest="re_name",
        )
        item_filter_parser.add_argument(
            "-ft-id",
            "--filter-id",
            "--filter-metadata-id",
            help="Filter by item metadata ID using regular expression",
            dest="re_id",
        )
        item_filter_parser.add_argument(
            "-ft-c",
            "--filter-class",
            help="Filter by item class(es). Case sensitive.",
            nargs="*",
            dest="item_class",
        )
        item_filter_parser.add_argument(
            "-ft-cid",
            "--filter-class-id",
            help="Filter by item class ID(s). Case sensitive.",
            nargs="*",
            dest="item_class_id",
        )

    def add_default_parsers(self, *args, type=None, **kwargs):
        super().add_default_parsers(*args, **kwargs)
        parser = kwargs["parser"]
        self.add_format_argument(parser)
        parser.add_argument(
            "--disable-english-file-links",
            help="Disables putting english file links in inventory icon for non English languages",
            action="store_false",
            dest="english_file_link",
            default=True,
        )
        kwargs["parser"].add_argument(
            "--omit-skill-data",
            action="store_true",
            help="Don't export skill data for gem items.",
            dest="omit_skill_data",
        )

        if type == "item":
            self.add_image_arguments(parser)


class ItemsParser(SkillParserShared):
    _regex_format = re.compile(r"(?P<index>x|y|z)" r"(?:[\W]*)" r"(?P<tag>%|second)", re.IGNORECASE)

    # Core files we need to load
    _files = [
        "BaseItemTypes.datc64",
    ]

    # Core translations we need
    _translations = [
        "stat_descriptions.csd",
        "gem_stat_descriptions.csd",
        "skill_stat_descriptions.csd",
        "active_skill_gem_stat_descriptions.csd",
    ]

    _item_column_index_filter = partialmethod(
        SkillParserShared._column_index_filter,
        dat_file_name="BaseItemTypes.dat64",
        error_msg="Several items have not been found:\n%s",
    )

    # Item inventory icons are scaled down so that this is the largest dimension
    _ICON_MAX_DIMENSION = 420

    _IGNORE_DROP_LEVEL_CLASSES = (
        "Active Skill Gem",
        "Meta Skill Gem",
        "InstanceLocalItem",
    )

    _DROP_DISABLED_ITEMS_BY_ID = set()  # Leave empty

    # For some reason these items have different drop level in game and in BaseItemTypes.dat
    _DROP_LEVEL_BY_ID = {
        # =================================================================
        # Amulets
        # =================================================================
        "Metadata/Items/Amulets/FourAmulet8": 22,
        # =================================================================
        # Sceptres
        # =================================================================
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre6a": 24,
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre6b": 24,
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre6c": 24,
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptreUnique1": 24,
    }

    _REQUIRED_LEVEL_BY_ID = {
        # =================================================================
        # Amulets
        # =================================================================
        "Metadata/Items/Amulets/FourAmulet8": 24,
        # =================================================================
        # Staves
        # =================================================================
        "Metadata/Items/Weapons/TwoHandWeapons/Staves/FourStaff3": 1,
    }

    # Skill gems that only another ascendancy grants, so Gemling Legionnaire can't use them with
    # Advanced Thaumaturgy. Don't add gems that can also be obtained in another way, such as the
    # Kalguuran gems that Infiltrator can choose from.
    _NO_ALT_QUALITY_BY_ID = {
        "Metadata/Items/Gems/SkillGemDemonMagus",
        "Metadata/Items/Gems/SkillGemLeechBearer",  # Blood Reservoir
    }

    _FORCE_INVENTORY_ICON_BY_ID = {
        # =================================================================
        # Skill Gems
        # =================================================================
        # Ascendancy granted
        "Metadata/Items/Gem/SkillGemAscendancyAncestralSpirits": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyBleedingConcoction": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyBloodBoil": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyDemonForm": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyElementalExpression": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyElementalStorm": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyEncasedInJade": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyExplosiveConcoction": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyFireSpellOnHit": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyFulminatingConcoction": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyInfuseWeapon": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyIntoTheBreach": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyLifeRemnants": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyManifestWeapon": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyMeditate": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyPoisonousConcoction": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyRitualSacrifice": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyShatteringConcoction": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancySorceryWard": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancySummonInfernalHound": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancySupportingFire": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyTemperWeapon": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyTemporalRift": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyTimeFreeze": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyTimeSnap": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyUnboundAvatar": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyUnleash": "Ascendancy",
        "Metadata/Items/Gem/SkillGemTriggeredAbyssalApparition": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendanyMetaDeadeyeMarks": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyInevitableAgony": "Ascendancy",
        "Metadata/Items/Gem/SkillGemAscendancyTemperWeapon": "Ascendancy",
        # Item granted
        "Metadata/Items/Gem/SkillGemBoneBlast": "Item",
        "Metadata/Items/Gems/SkillGemCastOnBlock": "Item",
        "Metadata/Items/Gems/SkillGemCastOnCharmUse": "Item",
        "Metadata/Items/Gems/SkillGemChaosbolt": "Item",
        "Metadata/Items/Gem/SkillGemChaoticInfusion": "Item",
        "Metadata/Items/Gems/SkillGemCorpseCloud": "Item",
        "Metadata/Items/Gems/SkillGemDiscipline": "Item",
        "Metadata/Items/Gems/SkillGemFirebolt": "Item",
        "Metadata/Items/Gems/SkillGemFreezingShards": "Item",
        "Metadata/Items/Gems/SkillGemLightningSpellOnHit": "Item",
        "Metadata/Items/Gem/SkillGemMalice": "Item",
        "Metadata/Items/Gem/SkillGemManaDrain": "Item",
        "Metadata/Items/Gem/SkillGemParry": "Item",
        "Metadata/Items/Gems/SkillGemPowerSiphon": "Item",
        "Metadata/Items/Gems/SkillGemPurityOfFire": "Item",
        "Metadata/Items/Gems/SkillGemPurityOfIce": "Item",
        "Metadata/Items/Gems/SkillGemPurityOfLightning": "Item",
        "Metadata/Items/Gem/SkillGemShieldBlock": "Item",
        "Metadata/Items/Gems/SkillGemSigilOfPower": "Item",
        "Metadata/Items/Gems/SkillGemSkeletalWarriorWeaponSkill": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultSpearThrow": "Item",
        "Metadata/Items/Gems/SkillGemVolatileDead": "Item",
        "Metadata/items/Gems/SkillGemStaffUnleash": "Item",
        "Metadata/Items/Gem/SkillGemBlinkSandPlayer": "Item",
        "Metadata/Items/Gem/SkillGemUniqueEarthboundTriggeredSpark": "Item",
        "Metadata/Items/Gem/SkillGemUniqueBreachLightningBolt": "Item",
        "Metadata/Items/Gems/SkillGemLightningBolt": "Item",
        "Metadata/Items/Gem/SkillGemSolarOrb": "Item",
        "Metadata/items/Gems/SkillGemStaffConsecrate": "Item",
        "Metadata/Items/Gems/SkillGemHisFoulEmergence": "Item",
        "Metadata/Items/Gems/SkillGemVileDisruption": "Item",
        "Metadata/Items/Gems/SkillGemScatteringCalamity": "Item",
        "Metadata/Items/Gems/SkillGemHisWinnowingFlame": "Item",
        "Metadata/Items/Gem/SkillGemCrossbowRequiem": "Item",
        "Metadata/Items/Gem/SkillGemSpellslinger": "Item",
        "Metadata/Items/Gem/SkillGemGeminiSurge": "Item",
        "Metadata/Items/Gems/SkillGemValakosCharge": "Item",
        "Metadata/Items/Gem/SkillGemPhantasmalArrow": "Item",
        "Metadata/Items/Gems/SkillGemCracklingPalm": "Item",
        "Metadata/Items/Gems/SkillGemEnervatingNova": "Item",
        "Metadata/Items/Gem/SkillGemFeastOfFlesh": "Item",
        "Metadata/Items/Gem/SkillGemFulmination": "Item",
        "Metadata/Items/Gems/SkillGemFuturePast": "Item",
        "Metadata/Items/Gems/SkillGemGalvanicField": "Item",
        "Metadata/Items/Gems/SkillGemImpurity": "Item",
        "Metadata/Items/Gem/SkillGemPinnacleOfPower": "Item",
        # Weapon default attacks
        "Metadata/Items/Gem/SkillGemPlayerDefault1HAxe": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefault2HAxe": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultAxeAxe": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefault1HSword": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefault2HSword": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultSwordSword": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefault1HMace": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefault2HMace": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultMaceMace": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultQuarterstaff": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultFlail": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultUnarmed": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultBow": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultCrossbow": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultSpear": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultDagger": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultDaggerDagger": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultClaw": "Item",
        "Metadata/Items/Gem/SkillGemPlayerDefaultClawClaw": "Item",
        # =================================================================
        # Body armours
        # =================================================================
        "Metadata/Items/Armours/BodyArmours/FourBodyStrDex4aEndgame": "Cloaked Mail",
        "Metadata/Items/Armours/BodyArmours/FourBodyStrDex4bEndgame": "Cloaked Mail",
        "Metadata/Items/Armours/BodyArmours/FourBodyStrDex4cEndgame": "Cloaked Mail",
        # =================================================================
        # Gloves
        # =================================================================
        "Metadata/Items/Armours/Gloves/FourGlovesInt3Cruel": "Stitched Gloves",
        "Metadata/Items/Armours/Gloves/FourGlovesInt7": "Leopold's Applause",
        # =================================================================
        # Bucklers
        # =================================================================
        "Metadata/Items/Armours/Shields/FourShieldDex3Endgame": "Plated Buckler",
        "Metadata/Items/Armours/Shields/FourShieldDex11": "Ornate Buckler",
        # =================================================================
        # Quest items
        # =================================================================
        "Metadata/Items/QuestItems/Gallows/Act1/CrowbellSkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Act1/UnaSkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Act2/SerpentClanCasterBossDrop": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Act2/FinalLetterSkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Act3/QuadrillaSkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Act4/BlindBeastSkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Interlude/FrozenPrisonerSkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Interlude/IceTusksSkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Interlude/InterludePart2SkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/Gallows/Interlude/InterludeFinalSkillBook": "Book of Specialisation",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric1": "Crystalline Core of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric3": "Crystalline Core of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric6": "Crystalline Core of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric9": "Crystalline Core of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric12": "Crystalline Core of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric15": "Crystalline Core of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps1": "Book of Unique Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps2": "Book of Unique Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps3": "Book of Unique Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps4": "Book of Unique Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps5": "Book of Unique Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookPinnacle1": "Arbiter's Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookPinnacle2": "Arbiter's Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookPinnacle3": "Arbiter's Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookPinnacle4": "Arbiter's Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBreach1": "Otherworldly Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBreach2": "Otherworldly Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBreach3": "Otherworldly Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBreach4": "Otherworldly Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookDelirium1": "Deranging Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookDelirium2": "Deranging Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookDelirium3": "Deranging Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookDelirium4": "Deranging Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookRitual1": "Ritualistic Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookRitual2": "Ritualistic Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookRitual3": "Ritualistic Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookRitual4": "Ritualistic Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookExpedition1": "Runic Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookExpedition2": "Runic Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookExpedition3": "Runic Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookExpedition4": "Runic Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookAbyss1": "Lightless Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookAbyss2": "Lightless Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookAbyss3": "Lightless Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookAbyss4": "Lightless Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss1": "Vanquisher's Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss2": "Vanquisher's Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss3": "Vanquisher's Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss4": "Vanquisher's Book of Knowledge",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss5": "Vanquisher's Book of Knowledge",
        "Metadata/Items/QuestItems/Gallows/Act1/ManorGargoyleDropCruel": "Candlemass' Essence",
        "Metadata/Items/QuestItems/Gallows/Act3/GoldIdol4": "Golden Idol",
        "Metadata/Items/QuestItems/Gallows/Act3/GoldIdol5": "Grand Idol",
        "Metadata/Items/QuestItems/Gallows/Act3/GoldIdol6": "Glorious Idol",
        "Metadata/Items/QuestItems/Gallows/Act3/SnakeLadyPotionConsumable4": "Venom Draught of Stone",
        "Metadata/Items/QuestItems/Gallows/Act3/SnakeLadyPotionConsumable5": "Venom Draught of the Veil",
        "Metadata/Items/QuestItems/Gallows/Act3/SnakeLadyPotionConsumable6": "Venom Draught of Clarity",
    }

    _NAME_OVERRIDE_BY_ID = {"English": {}}

    # Override also name in infobox (temporary, maybe)
    _NAME_OVERRIDE_BY_ID_2 = {
        "English": {
            # =================================================================
            # Support Gems
            # =================================================================
            "Metadata/Items/Gem/SupportGemLivingLightning": "Living Lightning I",
            "Metadata/Items/Gem/SupportGemAmbrosia": "Ambrosia I",
            "Metadata/Items/Gem/SupportGemSingleOut": "Mark for Death I",
            "Metadata/Items/Gems/SupportGemMarkOfSiphoning": "Mark of Siphoning I",
            "Metadata/Items/Gems/SupportGemThrillOfTheKill": "Thrill of the Kill I",
            "Metadata/Items/Gems/SupportGemExplosiveGrowth": "Accelerated Growth I",
            "Metadata/Items/Gems/SupportGemFanTheFlames": "Fan The Flames I",
            # =================================================================
            # Skill Gems
            # =================================================================
            # Items show these skills under another name
            "Metadata/Items/Gem/SkillGemEngulfInDarknessFromHitWithChaosSkills": "Grasp of Darkness",
            "Metadata/Items/Gems/SkillGemTriggeredMoonbeamFromPowerCharge": "Moonbeam",
            "Metadata/Items/Gems/SkillGemTriggeredToxicPustuleOnPoison": "Poison Pustule",
            # =================================================================
            # Quest Items
            # =================================================================
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric1": "Crystalline Core of Knowledge",
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps1": "Book of Unique Knowledge",
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookPinnacle1": "Arbiter's Book of Knowledge",
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBreach1": "Otherworldly Book of Knowledge",
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookDelirium1": "Deranging Book of Knowledge",
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookRitual1": "Ritualistic Book of Knowledge",
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookExpedition1": "Runic Book of Knowledge",
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookAbyss1": "Lightless Book of Knowledge",
            "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss1": "Vanquisher's Book of Knowledge",
            # =================================================================
            # Uncut Gems
            # =================================================================
            "Metadata/Items/Gems/SkillGemUncut1": "Uncut Skill Gem",
            "Metadata/Items/Gems/SupportGemUncut1": "Uncut Support Gem",
            "Metadata/Items/Gems/ReservationGemUncut4": "Uncut Spirit Gem",
            "Metadata/Items/Gems/SkillGemUncutQuest1": "Uncut Skill Gem",
        }
    }

    _NAME_APPENDIX_BY_ID = {
        "English": {
            # =================================================================
            # Skill Gems
            # =================================================================
            "Metadata/Items/Gem/SkillGemAscendancyUnleash": " (Chronomancer skill)",
            "Metadata/items/Gems/SkillGemStaffUnleash": " (skill)",
            "Metadata/Items/Gems/SkillGemFlammability": " (skill gem)",
            "Metadata/Items/Gem/SkillGemUniqueBreachLightningBolt": " (Choir of the Storm)",
            "Metadata/Items/Gems/SkillGemLightningBolt": "",
            "Metadata/Items/Gem/SkillGemBlinkSandPlayer": " (Sands of Silk)",
            "Metadata/Items/Gem/SkillGemBlink": "",
            "Metadata/Items/Gems/SkillGemByrnabasTornadoCold": " (Cold)",
            "Metadata/Items/Gems/SkillGemByrnabasTornadoLightning": " (Lightning)",
            "Metadata/Items/Gem/SkillGemUniqueEarthboundTriggeredSpark": " (Earthbound)",
            "Metadata/Items/Gems/SkillGemSpark": "",
            "Metadata/Items/Gems/SkillGemBriarpatch": " (skill gem)",
            # Several gems share these names, the others are versions of the same skill
            "Metadata/Items/Gems/SkillGemConductiveRunes": "",
            "Metadata/Items/Gems/SkillGemFragmentsOfThePast": "",
            "Metadata/Items/Gems/SkillGemLeylines": "",
            "Metadata/Items/Gems/SkillGemRemnantsOfKalguur": "",
            "Metadata/Items/Gems/SkillGemRendingDash": "",
            "Metadata/Items/Gem/SkillGemWitheringPresence": "",
            "Metadata/Items/Gem/SkillGemParry": " (skill)",
            # Another page has the name
            "Metadata/Items/Gems/SkillGemBastionOfLight": " (skill)",
            "Metadata/Items/Gem/SkillGemTrapConduit": " (skill)",
            "Metadata/Items/Gem/SkillGemPlayerDefaultGrenadeLauncher": " (skill)",
            "Metadata/Items/Gems/SkillGemTriggeredIceFragmentsOnHit": " (skill)",
            "Metadata/Items/Gem/SkillGemIdleHands": " (skill)",
            "Metadata/Items/Gem/SkillGemMountedCharge": " (skill)",
            "Metadata/Items/Gems/SkillGemTriggeredSkitteringStoneOnSlam": " (skill)",
            "Metadata/Items/Gems/SkillGemAscendancySquireCompanion": " (skill)",
            # Weapon attacks
            "Metadata/Items/Gem/SkillGemPlayerDefault1HAxe": " (one hand)",
            "Metadata/Items/Gem/SkillGemPlayerDefault2HAxe": " (two hand)",
            "Metadata/Items/Gem/SkillGemPlayerDefaultAxeAxe": " (dual wield)",
            "Metadata/Items/Gem/SkillGemPlayerDefault1HSword": " (one hand)",
            "Metadata/Items/Gem/SkillGemPlayerDefault2HSword": " (two hand)",
            "Metadata/Items/Gem/SkillGemPlayerDefaultSwordSword": " (dual wield)",
            "Metadata/Items/Gem/SkillGemPlayerDefaultSwordShield": " (sword and shield)",
            "Metadata/Items/Gem/SkillGemPlayerDefault1HMace": " (one hand)",
            "Metadata/Items/Gem/SkillGemPlayerDefault2HMace": " (two hand)",
            "Metadata/Items/Gem/SkillGemPlayerDefaultMaceMace": " (dual wield)",
            "Metadata/Items/Gem/SkillGemPlayerDefaultSpear": "",
            "Metadata/Items/Gem/SkillGemPlayerDefaultDagger": "",
            "Metadata/Items/Gem/SkillGemPlayerDefaultDaggerDagger": " (dual wield)",
            "Metadata/Items/Gem/SkillGemPlayerDefaultClaw": "",
            "Metadata/Items/Gem/SkillGemPlayerDefaultClawClaw": " (dual wield)",
            # =================================================================
            # Support Gems
            # =================================================================
            "Metadata/Items/Gems/SupportGemArcaneSurge": " (support gem)",
            "Metadata/Items/Gems/SupportGemElectrocute": " (support gem)",
            "Metadata/Items/Gems/SupportGemFork": " (support gem)",
            "Metadata/Items/Gems/SupportGemGlaciation": " (support gem)",
            "Metadata/Items/Gem/SupportGemHinder": " (support gem)",
            "Metadata/Items/Gem/SupportGemImpale": " (support gem)",
            "Metadata/Items/Gems/SupportGemBludgeon": " (support gem)",
            "Metadata/Items/Gems/SupportGemMaim": " (support gem)",
            "Metadata/Items/Gems/SupportGemConduction": " (support gem)",
            "Metadata/Items/Gem/SupportGemVolatility": " (support gem)",
            "Metadata/Items/Gem/SupportGemIncision": " (support gem)",
            "Metadata/Items/Gems/SupportGemDecay": " (support gem)",
            "Metadata/Items/Gems/SupportGemPinned": " (support gem)",
            "Metadata/Items/Gems/SupportGemWindBlades": " (support gem)",
            "Metadata/Items/Gems/SupportGemUnleash": "",
            # Items can trigger skills with the same names
            "Metadata/Items/Gem/SupportGemBoneShrapnel": "",
            "Metadata/Items/Gem/SupportGemCrater": "",
            "Metadata/Items/Gems/SupportGemElementalDischarge": "",
            "Metadata/Items/Gems/SupportGemElementalPenetration": "",
            # =================================================================
            # Uncut Gems
            # =================================================================
            "Metadata/Items/Gems/SkillGemUncutQuest1": " (quest item)",
            # =================================================================
            # Body armours
            # =================================================================
            # Ascetic Garb
            "Metadata/Items/Armours/BodyArmours/FourBodyDexInt8": "",
            "Metadata/Items/Armours/BodyArmours/FourBodyDexInt1Cruel": " (cruel base type)",
            "Metadata/Items/Armours/BodyArmours/FourBodyStrDex4aEndgame": " (Fire)",
            "Metadata/Items/Armours/BodyArmours/FourBodyStrDex4bEndgame": " (Cold)",
            "Metadata/Items/Armours/BodyArmours/FourBodyStrDex4cEndgame": " (Lightning)",
            "Metadata/Items/Armours/BodyArmours/FourBodyStrDex12a": " (Fire)",
            "Metadata/Items/Armours/BodyArmours/FourBodyStrDex12b": " (Cold)",
            "Metadata/Items/Armours/BodyArmours/FourBodyStrDex12c": " (Lightning)",
            # =================================================================
            # Gloves
            # =================================================================
            # =================================================================
            # Boots
            # =================================================================
            # Studded
            "Metadata/Items/Armours/Boots/FourBootsDex4": "",
            "Metadata/Items/Armours/Boots/FourBootsDex4Cruel": " (cruel base type)",
            # =================================================================
            # Bucklers
            # =================================================================
            # Ornate
            "Metadata/Items/Armours/Shields/FourShieldDex3Endgame": " (endgame base type)",
            "Metadata/Items/Armours/Shields/FourShieldDex11": "",
            # =================================================================
            # Sceptres
            # =================================================================
            "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre6a": " (Fire)",
            "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre6b": " (Cold)",
            "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre6c": " (Lightning)",
            "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptreUnique1": " (base type)",
            # =================================================================
            # Rings
            # =================================================================
            "Metadata/Items/Rings/FourRingBase": " (base type)",
            # =================================================================
            # Quest items
            # =================================================================
            "Metadata/Items/QuestItems/Gallows/Act1/CrowbellSkillBook": " (The Crowbell)",
            "Metadata/Items/QuestItems/Gallows/Act1/UnaSkillBook": " (The Lost Lute)",
            "Metadata/Items/QuestItems/Gallows/Act2/SerpentClanCasterBossDrop": " (Kabala, Constrictor Queen)",
            "Metadata/Items/QuestItems/Gallows/Act2/FinalLetterSkillBook": " (Tradition's Toll)",
            "Metadata/Items/QuestItems/Gallows/Act3/QuadrillaSkillBook": " (Mighty Silverfist)",
            "Metadata/Items/QuestItems/Gallows/Interlude/IceTusksSkillBook": " (Howling Winds)",
            "Metadata/Items/QuestItems/Gallows/Interlude/InterludePart2SkillBook": " (Clearing the Way)",
            "Metadata/Items/QuestItems/Gallows/Interlude/InterludeFinalSkillBook": " (Interlude)",
            "Metadata/Items/QuestItems/Gallows/Act1/ManorGargoyleDrop": "",
            "Metadata/Items/QuestItems/Gallows/Act1/ManorGargoyleDropCruel": " (Cruel)",
            # =================================================================
            # Map fragments
            # =================================================================
            "Metadata/Items/MapFragments/CurrencyAfflictionFragment": " (map fragment)",
        },
    }

    _LANG = {
        "English": {
            "Low": "Low Tier",
            "Mid": "Mid Tier",
            "High": "High Tier",
            "Uber": "Max Tier",
            "decoration": "%s (%s %s decoration)",
            "decoration_wounded": "%s (%s %s decoration, Wounded)",
            "of": "%s of %s",
            "descent": "Descent",
        },
    }

    # Skip items by class ID
    _EXCLUDE_CLASSES = {
        "HiddenItem",
        "AtlasUpgradeItem",
        "PantheonSoul",
        "MiscMapItem",
        "UniqueFragment",
        "IncursionItem",
        "Incubator",
        "ArchnemesisMod",
        "SentinelDrone",
        "MemoryLine",
        "SanctumSpecialRelic",
        "SkillGemToken",
        # Delve (poe1)
        "DelveSocketableCurrency",
        "DelveStackableSocketableCurrency",
        # Heist (poe1)
        "HeistContract",
        "HeistEquipmentWeapon",
        "HeistEquipmentTool",
        "HeistEquipmentUtility",
        "HeistEquipmentReward",
        "HeistBlueprint",
        "Trinket",
        "HeistObjective",
        # MTX
        "HideoutDoodad",
        "Microtransaction",
        "GiftBox",
        "ConventionTreasure",
        # Old uncuts
        "UncutSkillGem_OLD",
        "UncutSupportGem_OLD",
        "UncutReservationGem_OLD",
        # Not released yet
        "Claw",
        "Flail",
        "One Hand Axe",
        "Two Hand Axe",
        "DivinationCard",
        # 0.4.0 Atziri's temple stuff
        "IncursionArm",
        "IncursionLeg",
    }

    # Unreleased or disabled items to avoid exporting to the wiki
    _SKIP_ITEMS_BY_ID = {
        # =================================================================
        # Skill Gems
        # =================================================================
        "Metadata/Items/Gem/SkillGemAscendancyUnleash",  # because have the same skill_id as staff one
        "Metadata/Items/Gem/SkillGemUnusable",
        "Metadata/Items/Gems/SkillGemSummonBeast",
        "Metadata/Items/Gems/SkillGemSummonSpectre",
        "Metadata/Items/Gems/SkillGemWither",
        "Metadata/Items/Gems/SkillGemCastOnDeath",
        "Metadata/Items/Gems/SkillGemCastOnMeleeKill",
        "Metadata/Items/Gems/SkillGemCastOnMeleeStun",
        "Metadata/Items/Gems/SkillGemCastWhenDamageTaken",
        "Metadata/Items/Gems/SkillGemCastWhenStunned",
        "Metadata/Items/Gems/SkillGemCastWhileChannelling",
        "Metadata/Items/Gems/SkillGemDarkPact",
        "Metadata/Items/Gem/SkillGemDetonateMinion",
        "Metadata/Items/Gem/SkillGemElementalSiphon",
        "Metadata/Items/Gem/SkillGemHydra",
        "Metadata/Items/Gems/SkillGemSpinningInferno",
        "Metadata/Items/Gems/SkillGemSummonMercenaryCompanion",
        "Metadata/Items/Gem/SkillGemPlaytestAttack",
        "Metadata/Items/Gem/SkillGemPlaytestSpell",
        "Metadata/Items/Gem/SkillGemPlaytestSlam",
        "Metadata/Items/Gem/SkillGemPlayerDefaultSpearOffHand",
        # Item granted versions
        "Metadata/Items/Gems/SkillGemSkeletalWarrior",
        "Metadata/Items/Gems/SkillGemCorpsewadeCorpseCloud",
        "Metadata/Items/Gem/SkillGemUniqueDuskVigilTriggeredBlazingCluster",
        "Metadata/Items/Gems/UniqueSkillGemHeraldOfAsh",
        "Metadata/Items/Gems/UniqueSkillGemHeraldOfIce",
        "Metadata/Items/Gems/UniqueSkillGemHeraldOfThunder",
        "Metadata/Items/Gems/UniqueSkillGemWitheringPresence",
        # New 0.3.0
        "Metadata/Items/Gem/SkillGemIceFragments",
        "Metadata/Items/Gems/SkillGemDarkTempest",
        "Metadata/Items/Gems/SkillGemCastCurseOnBlock",
        "Metadata/Items/Gems/SkillGemSoulCrystal",
        # New 0.4.0
        "Metadata/Items/Gem/SkillGemPrimalAvatar",
        # Unreleased weapon default attacks
        "Metadata/Items/Gem/SkillGemPlayerDefaultClaw",
        "Metadata/Items/Gem/SkillGemPlayerDefaultClawClaw",
        # =================================================================
        # Support Gems
        # =================================================================
        "Metadata/Items/Gems/SupportGemChanceToFreeze",
        "Metadata/Items/Gems/SupportEnervation",
        "Metadata/Items/Gems/SupportGemFusillade",
        "Metadata/Items/Gems/SupportGemFrozenVortex",
        "Metadata/Items/Gems/SupportGemInfusion",
        "Metadata/Items/Gems/SupportGemInvocation",
        "Metadata/Items/Gem/SupportGemNadir",
        "Metadata/Items/Gem/SupportGemSoulbreaker",
        "Metadata/Items/Gems/SupportGemSpreadingFrost",
        "Metadata/Items/Gem/SupportGemUndermine",
        "Metadata/Items/Gem/SupportGemHoarfrost",
        "Metadata/Items/Gems/SupportGemShockSiphon",
        # New 0.3.0
        "Metadata/Items/Gem/SupportGemAdhereThree",
        "Metadata/Items/Gems/SupportGemAftershockThree",
        "Metadata/Items/Gem/SupportGemAncestralCallThree",
        "Metadata/Items/Gems/SupportGemDiscombobulate",  # EA only
        "Metadata/Items/Gem/SupportGemBloodintheEyes",  # EA only
        "Metadata/Items/Gems/SupportGemOverabundanceThree",
        "Metadata/Items/Gems/SupportGemPersistenceThree",
        "Metadata/Items/Gem/SupportGemGrudge",
        "Metadata/Items/Gem/SupportGemUnsteadyTempo",  # Removed
        # New 0.3.1
        "Metadata/Items/Gem/SupportGemFlamePillar",
        # New 0.4.0
        "Metadata/Items/Gem/SupportGemHideOfHelbrym",
        "Metadata/Items/Gem/SupportGemRicochetThree",  # EA only
        "Metadata/Items/Gem/SupportGemGreatwoodTwo",  # Removed
        "Metadata/Items/Gems/SupportGemFontofRage",  # Removed
        # =================================================================
        # Amulets
        # =================================================================
        "Metadata/Items/Amulets/FourAmuletDelirium1",
        # =================================================================
        # Rings
        # =================================================================
        "Metadata/Items/Rings/RingDemigods1",
        # =================================================================
        # Belts
        # =================================================================
        "Metadata/Items/Belts/BeltDemigods1",
        # =================================================================
        # Charms
        # =================================================================
        "Metadata/Items/Flasks/FourCharm13",
        # =================================================================
        # Body armours
        # =================================================================
        "Metadata/Items/Armours/BodyArmours/BodyDemigods1",
        "Metadata/Items/Armours/BodyArmours/FourBodyDemigod",
        # =================================================================
        # Helmets
        # =================================================================
        "Metadata/Items/Armours/Helmets/HelmetWreath1",
        "Metadata/Items/Armours/Helmets/HelmetDemigods1",
        # =================================================================
        # Gloves
        # =================================================================
        "Metadata/Items/Armours/Gloves/GlovesDemigods1",
        "Metadata/Items/Armours/Gloves/FourGlovesDemigod",
        # =================================================================
        # Boots
        # =================================================================
        "Metadata/Items/Armours/Boots/BootsDemigods1",
        "Metadata/Items/Armours/Boots/FourBootsDemigod",
        # =================================================================
        # Shields
        # =================================================================
        "Metadata/Items/Armours/Shields/ShieldDemigods",
        "Metadata/Items/Armours/Shields/FourShieldDemigod",
        "Metadata/Items/Armours/Shields/FourShieldStrInt9",
        "Metadata/Items/Armours/Shields/FourShieldStrInt10",
        # =================================================================
        # Bows
        # =================================================================
        "Metadata/Items/Weapons/TwoHandWeapons/Bows/FourBow9Endgame",
        # =================================================================
        # Staves
        # =================================================================
        "Metadata/Items/Weapons/TwoHandWeapons/Staves/FourStaff9",
        "Metadata/Items/Weapons/TwoHandWeapons/Staves/FourStaff13",
        "Metadata/Items/Weapons/TwoHandWeapons/Staves/FourStaff14",
        # =================================================================
        # Wands
        # =================================================================
        "Metadata/Items/Weapons/OneHandWeapons/Wands/FourWand10",
        "Metadata/Items/Weapons/OneHandWeapons/Wands/FourWand11",
        "Metadata/Items/Weapons/OneHandWeapons/Wands/FourWand12",
        # =================================================================
        # Sceptres
        # =================================================================
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre3",
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre5",
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre7",
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre9",
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre11",
        "Metadata/Items/Weapons/OneHandWeapons/Sceptres/FourSceptre13",
        # =================================================================
        # Spears
        # =================================================================
        # EA only, mod have 50% while item 100%
        # "Metadata/Items/Weapons/OneHandWeapons/OneHandSpears/FourSpear12",
        # =================================================================
        # Fishing rods
        # =================================================================
        "Metadata/Items/Weapons/TwoHandWeapon/FishingRods/FishingRod1",
        # =================================================================
        # Currency items
        # =================================================================
        "Metadata/Items/Currency/CurrencyIdentificationShard",
        "Metadata/Items/Currency/CurrencyPortal",
        "Metadata/Items/Currency/CurrencyPassiveRefund",
        "Metadata/Items/Currency/CurrencyAtlasPassiveRefund",
        "Metadata/Items/Currency/CurrencyConvertToNormal",
        "Metadata/Items/Currency/CurrencyUpgradeToRareShard",
        "Metadata/Items/Currency/CurrencyRerollMagic",
        "Metadata/Items/Currency/CurrencyRerollMagicShard",
        "Metadata/Items/Currency/CurrencyRerollRareShard",
        "Metadata/Items/Currency/CurrencyRerollUnique",
        "Metadata/Items/Currency/CurrencyRerollUniqueShard",
        "Metadata/Items/Currency/CurrencyAddModToRareShard",
        "Metadata/Items/Currency/CurrencyFractureRareShard",
        "Metadata/Items/Currency/CurrencyDuplicateShard",
        "Metadata/Items/Currency/CurrencyRerollSocketColours",
        "Metadata/Items/Currency/CurrencyRerollSocketLinks",
        "Metadata/Items/Currency/CurrencyRerollImplicit",
        "Metadata/Items/Currency/CurrencyRerollDefences",
        "Metadata/Items/Currency/CurrencyStrongboxQuality",
        "Metadata/Items/Currency/CurrencyStrongboxQualityShard",
        "Metadata/Items/Currency/CurrencyStrongboxQualityInfused",
        "Metadata/Items/Currency/CurrencyEnkindlingOrb",
        "Metadata/Items/Currency/CurrencyInstillingOrb",
        "Metadata/Items/Currency/CurrencyRerollSkillQualityType",
        "Metadata/Items/Currency/CurrencyRerollSupportQualityType",
        "Metadata/Items/Currency/CurrencyAddGemExperience",
        "Metadata/Items/Currency/CurrencyRemoveModShard",
        "Metadata/Items/Currency/CurrencyUpgradeMapTier",
        "Metadata/Items/Currency/CurrencyUpgradeMapTierShard",
        "Metadata/Items/Currency/CurrencyRerollMapType",
        "Metadata/Items/Currency/CurrencyRerollMapTypeShard",
        "Metadata/Items/Currency/CurrencyImprint",
        "Metadata/Items/Currency/CurrencyImprintOrb",
        "Metadata/Items/Currency/CurrencyExtractOil",
        "Metadata/Items/Currency/CurrencyItemiseCapturedMonster",
        "Metadata/Items/Currency/CurrencyItemisedCapturedMonster",
        "Metadata/Items/Currency/CurrencyUpgradeToRareAndSetSockets",
        "Metadata/Items/Currency/CurrencyUpgradeToRareAndSetSocketsShard",
        "Metadata/Items/Currency/CurrencyConflictOrb",
        "Metadata/Items/Currency/CurrencyUpgradeInfluenceMod",
        "Metadata/Items/Currency/CurrencySilverCoin",
        "Metadata/Items/Currency/CurrencyRitualSplinter",
        "Metadata/Items/Currency/CurrencyRitualStone",
        "Metadata/Items/MapFragments/CurrencyHarvestBossKey",
        "Metadata/Items/Heist/HeistCoin",
        "Metadata/Items/Currency/CurrencyHeistArmourEnchant",
        "Metadata/Items/Currency/CurrencyHeistWeaponEnchant",
        "Metadata/Items/AtlasExiles/AddModToRareCrusader",
        "Metadata/Items/AtlasExiles/AddModToRareHunter",
        "Metadata/Items/AtlasExiles/AddModToRareRedeemer",
        "Metadata/Items/AtlasExiles/AddModToRareWarlord",
        "Metadata/Items/AtlasExiles/ApplyInfluence",
        "Metadata/Items/Currency/CurrencyMapQuality",
        "Metadata/Items/Currency/CurrencyItemisedProphecy",
        "Metadata/Items/Currency/CurrencyPerandusCoin",
        "Metadata/Items/Currency/CurrencyItemiseSextantModifier",
        "Metadata/Items/Currency/CurrencyRespecShapersOrb",
        "Metadata/Items/Currency/CurrencyToucanFeather",
        "Metadata/Items/Currency/CurrencyKiwiFeather",
        "Metadata/Items/Currency/CurrencyVultureFeather",
        "Metadata/Items/Currency/CurrencyPeacockFeather",
        "Metadata/Items/Currency/CurrencySkillGemToken",
        "Metadata/Items/Currency/CurrencyIncursionCorrupt1",
        # New 0.4.0
        "Metadata/Items/Currency/CurrencyIncursionExtractAllSocketablesBench",
        # =================================================================
        # SoulCores
        # =================================================================
        # Tempered runes
        "Metadata/Items/SoulCores/RunePhysicalLesser",
        "Metadata/Items/SoulCores/RunePhysical",
        "Metadata/Items/SoulCores/RunePhysicalGreater",
        # =================================================================
        # Vault key items
        # =================================================================
        "Metadata/Items/MapFragments/VaultKeySanctumBase",
        "Metadata/Items/MapFragments/ClassicVaultKey",
        "Metadata/Items/MapFragments/UberShaperVaultKey",
        "Metadata/Items/MapFragments/UberUberElderVaultKey",
        "Metadata/Items/MapFragments/UberVenariusVaultKey",
        "Metadata/Items/MapFragments/UberSirusVaultKey",
        "Metadata/Items/MapFragments/UberMavenVaultKey",
        "Metadata/Items/MapFragments/UberSearingExarchVaultKey",
        "Metadata/Items/MapFragments/UberEaterOfWorldsVaultKey",
        "Metadata/Items/MapFragments/VaalVaultKey",
        "Metadata/Items/MapFragments/VoidbornVaultKey",
        "Metadata/Items/MapFragments/TencentVoidbornVaultKey",
        "Metadata/Items/MapFragments/340VaultKey",
        # =================================================================
        # Quest items
        # =================================================================
        # Books merged into 1
        "Metadata/Items/QuestItems/Gallows/Act1/UnaSkillBook",
        "Metadata/Items/QuestItems/Gallows/Act2/SerpentClanCasterBossDrop",
        "Metadata/Items/QuestItems/Gallows/Act2/FinalLetterSkillBook",
        "Metadata/Items/QuestItems/Gallows/Act3/QuadrillaSkillBook",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric6",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric9",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric12",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric15",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookUniqueMaps5",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookPinnacle2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookPinnacle3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookPinnacle4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBreach2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBreach3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBreach4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookDelirium2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookDelirium3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookDelirium4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookRitual2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookRitual3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookRitual4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookExpedition2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookExpedition3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookExpedition4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookAbyss2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookAbyss3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookAbyss4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss3",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBoss5",
        # New in PoE2
        "Metadata/Items/QuestItems/Gallows/Act3/BogWitchSkillBook",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric2",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric4",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric5",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric7",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric8",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric10",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric11",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric13",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookGeneric14",
        "Metadata/Items/QuestItems/Gallows/Act1/FinnsPotion",
        "Metadata/Items/QuestItems/Gallows/Act2/BurningHeart",
        "Metadata/Items/QuestItems/Gallows/Act2/DjinnFlaskEmpty",
        "Metadata/Items/QuestItems/Gallows/Act2/DjinnFlaskFull",
        "Metadata/Items/QuestItems/Gallows/Act2/MaggotHusk",
        # New 0.3.0
        "Metadata/Items/QuestItems/Gallows/Interlude/QimarWaterVial_02",
        "Metadata/Items/QuestItems/Gallows/Interlude/QimarWaterVial_03",
        "Metadata/Items/QuestItems/Gallows/Act4/PrisonerRegeneratingLiver",
        "Metadata/Items/QuestItems/Gallows/Act4/HalfDigestedSulphite",
        "Metadata/Items/QuestItems/Gallows/Act4/ScourgeOfTheSkiesTalons",
        # Old from PoE1
        "Metadata/Items/QuestItems/SkillBooks/DelevelBook",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookElder",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookMaven",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookTangle",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookCleansingFire",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookInfiniteHunger",
        "Metadata/Items/QuestItems/SkillBooks/AtlasSkillBookBlackStar",
        "Metadata/Items/QuestItems/SkillBooks/Descent2_1",
        "Metadata/Items/QuestItems/SkillBooks/Descent2_2",
        "Metadata/Items/QuestItems/SkillBooks/Descent2_3",
        "Metadata/Items/QuestItems/SkillBooks/Descent2_4",
        "Metadata/Items/QuestItems/Act11/MavenMapDeviceAlteration",
        "Metadata/Items/QuestItems/Act11/TangleMapDeviceAlteration",
        "Metadata/Items/QuestItems/Act11/CleansingFireMapDeviceAlteration",
        "Metadata/Items/QuestItems/Sentinel/Controller",
        # =================================================================
        # Instance items
        # =================================================================
        "Metadata/Items/QuestItems/Gallows/Act4/PrisonKey",
        "Metadata/Items/QuestItems/Gallows/Act4/Shovel",
        # =================================================================
        # Swords
        # =================================================================
        "Metadata/Items/Weapons/OneHandWeapons/OneHandSwords/FourOneHandSwordDemigod",
        "Metadata/Items/Weapons/TwoHandWeapons/TwoHandSwords/TwoHandSwordDev",
        # =================================================================
        # Misc
        # =================================================================
        # New in PoE2
        "Metadata/Items/Ultimatum/UltimatumKeySpecial",
        "Metadata/Items/Sanctum/SanctumBronzeKeyDrop",
        "Metadata/Items/Sanctum/SanctumSilverKeyDrop",
        "Metadata/Items/Sanctum/SanctumGoldKeyDrop",
        "Metadata/Items/QuestItems/Gallows/Act3/VaalKeyGemMedium2",
        "Metadata/Items/QuestItems/Gallows/Act3/VaalKeyGemMedium3",
        "Metadata/Items/QuestItems/Gallows/Act3/VaalKeyGem2",
        "Metadata/Items/QuestItems/Gallows/Act3/VaalKeyGem3",
        "Metadata/Items/QuestItems/Gallows/Act3/VaalKeyGem4",
        "Metadata/Items/QuestItems/Gallows/Act3/VaalKeyGem5",
        # Old from PoE1
        "Metadata/Items/Heist/HeistEquipmentToolTest",
        "Metadata/Items/Heist/HeistEquipmentWeaponTest",
        "Metadata/Items/Heist/HeistEquipmentUtilityTest",
        "Metadata/Items/Heist/HeistEquipmentRewardTest",
        "Metadata/Items/Weapons/OneHandWeapons/OneHandSwords/StormBladeOneHand",
        "Metadata/Items/Weapons/TwoHandWeapons/TwoHandSwords/StormBladeTwoHand",
        "Metadata/Items/Weapons/OneHandWeapons/Daggers/EtherealBlade1",
        "Metadata/items/Weapons/OneHandWeapons/OneHandSwords/OneHandSwordDemigods1",
        "Metadata/Items/Classic/MysteryLeaguestone",
        "Metadata/Items/MapFragments/CurrencyFragmentPantheonFlask",
        "Metadata/Items/MapFragments/RitualFragment",
        "Metadata/Items/MapFragments/RiteOfTheNamelessFragment",  # Has no name
        "Metadata/Items/MapFragments/CurrencyMavenKey",
        "Metadata/Items/MapFragments/CurrencyMavenKeyFragment",
        # =================================================================
        # Old map fragments
        # =================================================================
        "Metadata/Items/MapFragments/VaalFragment1_1",
        "Metadata/Items/MapFragments/VaalFragment1_2",
        "Metadata/Items/MapFragments/VaalFragment1_3",
        "Metadata/Items/MapFragments/VaalFragment1_4",
        "Metadata/Items/MapFragments/VaalFragment2_1",
        "Metadata/Items/MapFragments/VaalFragment2_2",
        "Metadata/Items/MapFragments/VaalFragment2_3",
        "Metadata/Items/MapFragments/VaalFragment2_4",
        "Metadata/Items/MapFragments/ProphecyFragment1",
        "Metadata/Items/MapFragments/ProphecyFragment2",
        "Metadata/Items/MapFragments/ProphecyFragment3",
        "Metadata/Items/MapFragments/ProphecyFragment4",
        "Metadata/Items/MapFragments/ShaperFragment1",
        "Metadata/Items/MapFragments/ShaperFragment2",
        "Metadata/Items/MapFragments/ShaperFragment3",
        "Metadata/Items/MapFragments/ShaperFragment4",
        "Metadata/Items/MapFragments/FragmentPantheonFlask",
        "Metadata/Items/MapFragments/BreachFragmentFire",
        "Metadata/Items/MapFragments/BreachFragmentCold",
        "Metadata/Items/MapFragments/BreachFragmentLightning",
        "Metadata/Items/MapFragments/BreachFragmentPhysical",
        "Metadata/Items/MapFragments/BreachFragmentChaos",
        "Metadata/Items/Labyrinth/OfferingToTheGoddess",
    }

    _ITEM_SKIP_PATTERNS = {
        "Active Skill Gem": {
            r"SkillGemUnknown",
        },
        "Support Skill Gem": {
            r"SupportGemUnknown",
        },
        "UncutSkillGemStackable": {
            r"SkillGemUncut(?!1$)\d+",
        },
        "UncutSupportGemStackable": {
            r"SupportGemUncut(?!1$)\d+",
        },
        "UncutReservationGemStackable": {
            r"ReservationGemUncut(?!4$)\d+",
        },
        "StackableCurrency": {
            r"CurrencyEldritch",
            r"ScoutingReports",
            r"CurrencySealMap",
            r"CurrencyItemisedSextant",
            r"CurrencyHellscape",
            r"HarvestSeed",
            r"CurrencyLegion",
            r"CurrencyIncursionVial",
            r"CurrencyDelveCrafting",
            r"CurrencyBreach[^S]",
            r"CurrencyHarbinger",
            r"SentinelCurrency",
            r"BestiaryNet",
            r"RandomFossilOutcome",
            r"CurrencyAddAtlasMod",
        },
        "IncubatorStackable": {
            r"CurrencyIncubation",
        },
        "MapFragment": {
            r"Scarabs",
            r"CurrencyOfferingToTheGoddess",
            r"CurrencyLegion",
            r"Maven/MavenMap",
            r"CurrencyVaalFragment",
            r"CurrencyElderFragment",
            r"CurrencyShaperFragment",
            r"CurrencyProphecyFragment",
            r"CurrencyUberElderFragment",
            r"CurrencySirusFragment",
        },
        "MiscMapItem": {
            r"Maven/MavenMap",
        },
        "Breachstone": {
            r"CurrencyBreachFragment.+",
        },
        "QuestItem": {
            r"SkillBooks/Book-a",
            r"Heist/QuestItems",
            r"Heist/QuestContracts",
            r"ShaperMemoryFragments",
            r"MapUpgrades",
            r"Maven/MavenMap",
            r"MapFragments/Primordial/Quest",
        },
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._parsed_args = None
        self._language = config.get_option("language")
        if self._language != "English":
            self.rr2 = RelationalReader(
                path_or_file_system=self.file_system,
                files=["BaseItemTypes.dat64"],
                read_options={
                    "use_dat_value": False,
                    "auto_build_index": True,
                },
                raise_error_on_missing_relation=False,
                language="English",
            )
        else:
            self.rr2 = None
        self._skipped_items = self._build_skip_list()

    def _build_skip_list(self):
        skip_list = set()
        for item in self.rr["BaseItemTypes.dat64"]:
            if item["ItemClass"]["Id"] in self._EXCLUDE_CLASSES:
                skip_list.add(item["Id"])
            elif item["Id"] in self._SKIP_ITEMS_BY_ID:
                skip_list.add(item["Id"])
            elif item["ItemClass"]["Id"] in self._ITEM_SKIP_PATTERNS:
                for pattern in self._ITEM_SKIP_PATTERNS[item["ItemClass"]["Id"]]:
                    if re.search(pattern, item["Id"], flags=re.IGNORECASE):
                        skip_list.add(item["Id"])
        return skip_list

    def _in_skip_list(self, item):
        return item and item["Id"] in self._skipped_items

    def _skill_gem(self, infobox: OrderedDict, base_item_type):
        try:
            skill_gem = self.rr["SkillGems.dat64"].index["BaseItemType"][base_item_type.rowid]
        except KeyError:
            return False

        result = []
        for gem_type in skill_gem["GemEffects"]:
            copy = infobox.copy()
            if self._skill_gem_type(copy, base_item_type, skill_gem, gem_type):
                result.append(copy)

        return result

    def _add_skill_sections(self, infobox, main_skill, additional_skills, minion_levels=None):
        """
        Add the other stat sets of the skill and the additional skills of the gem to stat_text.

        The wiki has no fields for them, so each one is a section with a heading, using the same
        layout as sections written by editors.
        """
        sections = []
        for stat_set in main_skill["AdditionalStatSets"]:
            sections.append(
                self._skill_section(main_skill, stat_set, main=infobox, minion_levels=minion_levels)
            )
        for skill in additional_skills or []:
            for stat_set in [skill["StatSet"], *skill["AdditionalStatSets"]]:
                sections.append(self._skill_section(skill, stat_set))
            minion_skill = self._command_minion_skill(skill)
            if minion_skill:
                for stat_set in minion_skill["AdditionalStatSets"]:
                    sections.append(
                        self._skill_section(
                            minion_skill, stat_set, main={}, minion_levels=self._minion_levels()
                        )
                    )
        # Attack and spell versions of a skill can look the same
        sections = list(OrderedDict.fromkeys(s for s in sections if s))
        if not sections:
            return

        main_text = infobox.get("stat_text")
        if main_text:
            label = main_skill["StatSet"]["Label"]
            if main_skill["AdditionalStatSets"] and label:
                main_text = self._section_heading(label["Text"]) + main_text
            elif infobox.get("active_skill_name"):
                main_text = self._section_heading(infobox["active_skill_name"]) + main_text
            sections.insert(0, main_text)
        # A stat set can also look the same as the first one
        infobox["stat_text"] = "<br><br>".join(OrderedDict.fromkeys(sections))

    # Columns that the unnamed skills of a gem can fill in the infobox
    _UNNAMED_SKILL_COLUMNS = (
        "stored_uses",
        "cooldown",
        "critical_strike_chance",
        "damage_multiplier",
    )

    def _add_unnamed_skills(self, primary, additional_skills):
        """
        Add the additional skills without a name to the infobox of a gem whose own skill has no text.

        The game shows them as part of the gem's own skill, such as the explosion of Shadow Illusion.
        Unnamed supports are internal, and aren't shown.
        """
        if primary.get("stat_text"):
            return

        fields = OrderedDict()
        texts = []
        for skill in additional_skills or []:
            active = skill["ActiveSkill"]
            if (
                skill["IsSupport"]
                or not active
                or active["DisplayedName"]
                or skill["StatSet"]["Label"]
            ):
                continue
            data = OrderedDict()
            self._skill(
                gra_eff=skill,
                infobox=data,
                parsed_args=self._parsed_args,
                max_level=20,
                stat_set=skill["StatSet"],
            )
            if data.get("stat_text"):
                texts.append(data["stat_text"])

            columns = list(self._UNNAMED_SKILL_COLUMNS)
            if "Attack" not in {t["Id"] for t in active["ActiveSkillTypes"]}:
                columns.remove("damage_multiplier")
            own_quality = "quality_type1_stat_text" in primary
            for key, value in data.items():
                column = re.sub(r"^(static|level\d+)_", "", key)
                if column in columns or (key.startswith("quality_type1_") and not own_quality):
                    fields.setdefault(key, value)

        if not texts:
            return
        fields["stat_text"] = "<br>".join(texts)

        # The gem's own skill has the default damage at every level
        if "level1_damage_multiplier" in fields:
            primary.pop("static_damage_multiplier", None)

        # Keep the usual order of the fields
        own = list(primary.items())
        primary.clear()
        for key, value in own:
            if key == "static_attack_speed_multiplier":
                for prefix in ("quality_", "static_"):
                    primary.update((k, v) for k, v in fields.items() if k.startswith(prefix))
            primary[key] = value
            if key.endswith("_level_requirement"):
                level = key[: -len("level_requirement")]
                primary.update((k, v) for k, v in fields.items() if k.startswith(level))
        primary.update(fields)

    @staticmethod
    def _section_heading(text):
        return "<big>{{c|gem|%s}}</big><br>" % text

    @staticmethod
    def _skill_value(data, key):
        """Value of a progression column, as a range if it changes with the level."""
        if "static_" + key in data:
            return data["static_" + key]
        values = [data[k] for k in (f"level{i}_{key}" for i in range(1, 21)) if k in data]
        if not values:
            return None
        if values[0] == values[-1]:
            return values[0]
        return f"({values[0]}-{values[-1]})"

    # The game files don't link the command of a minion gem to the skill the minion uses for it
    _COMMAND_MINION_SKILLS = {
        "CommandSkeletalReaversPlayer": "EnrageSkeletonReaverMinion",
        "CommandSkeletalBrutesPlayer": "ShatteringRoarSkeletalBruteMinion",
        "CommandSkeletalSniperPlayer": "GasShotSkeletonSniperMinion",
        "CommandSkeletalFrostMagePlayer": "IceArmourSkeletonMageMinion",
        "CommandSkeletalStormMagePlayer": "DeathStormSkeletonStormMageMinion",
        "CommandSkeletalArsonistPlayer": "DestructiveLinkSkeletonBombadierMinion",
        "CommandPackleaderPlayer": "GreatHuntPackleaderMinion",
        "CommandMistRavenPlayer": "MistRavenCommandDiveBomb",
        "CommandMadFlightPlayer": "TangmazuMadFlightMinion",
        "CommandInfernalHoundPlayer": "GSPlayerHellHoundSuicideExplode",
        "CommandWaterDjinnBubblePlayer": "WaterBubbleWaterDjinn",
        "CommandFireDjinnLivingBombPlayer": "LivingBombFireDjinn",
        "CommandSandDjinnKnifeThrowPlayer": "KnifeThrowSandDjinn",
        "CommandCorpseBeetleExplodePlayer": "CorpseBeetleExplode",
        "CommandDeathFromAbovePlayer": "DeathFromAboveDaemonMinion",
        # Gems that are only a command. Their command_minion_skill_index_offset is the place of the
        # skill in the list of the Djinn in MonsterVarieties
        "CommandWaterDjinnGroundBurstPlayer": "ChilledGroundBurstWaterDjinn",
        "CommandWaterDjinnESRechargePlayer": "ESRechargeForceRestartWaterDjinn",
        "CommandWaterDjinnOasisPlayer": "ChilledGroundOasisConvertWaterDjinn",
        "CommandSandDjinnExplosiveTeleportPlayer": "ExplosiveTeleportSandDjinn",
        "CommandSandDjinnHandSlamPlayer": "HandSlamSandDjinn",
        "CommandFireDjinnFireRunesPlayer": "FireRuneFireDjinn",
        "CommandFireDjinnMeteorPlayer": "MeteorFireDjinn",
        "CommandFireDjinnMassFusillade": "MassFusilladeFireDjinn",
    }

    def _command_minion_skill(self, skill):
        """The skill a minion uses for this command, or None if it isn't known."""
        skill_id = self._COMMAND_MINION_SKILLS.get(skill["Id"])
        if skill_id is None:
            return None
        return self.rr["GrantedEffects.dat64"].index["Id"][skill_id]

    def _minion_levels(self):
        """Level of a minion at gem level 1 to 20."""
        rows = sorted(self.rr["MinionGemLevelScaling.dat64"], key=lambda row: row["GemLevel"])
        return [row["MinionLevel"] for row in rows[:20]]

    def _command_name(self, skill):
        """Name of a minion command, such as "Command: Gas Arrow", or None if it isn't known."""
        minion_skill = self._command_minion_skill(skill)
        if minion_skill is None:
            return None
        return (
            skill["ActiveSkill"]["DisplayedName"]
            .format(minion_skill["ActiveSkill"]["DisplayedName"])
            .strip()
        )

    def _skill_section(self, skill, stat_set, main=None, minion_levels=None):
        """
        Text for one stat set. main is the infobox of the gem if the stat set belongs to its main
        skill, in which case only the properties that differ from it are added.
        Commands show the values of the skill the minion uses for them, but their own cost.
        """
        data = OrderedDict()
        self._skill(
            gra_eff=skill,
            infobox=data,
            parsed_args=self._parsed_args,
            max_level=20,
            stat_set=stat_set,
            minion_levels=minion_levels,
        )
        cost = self._skill_value(data, "cost_amounts")
        cost_types = data.get("static_cost_types")

        command_name = self._command_name(skill)
        minion_skill = self._command_minion_skill(skill)
        if minion_skill:
            skill = minion_skill
            data = OrderedDict()
            self._skill(
                gra_eff=skill,
                infobox=data,
                parsed_args=self._parsed_args,
                max_level=20,
                stat_set=skill["StatSet"],
                minion_levels=self._minion_levels(),
            )
            # Written with two decimals on the pages of these gems, like in the game
            for key in ("static_cooldown", "static_critical_strike_chance"):
                if key in data:
                    data[key] = f"{float(data[key]):.2f}"

        active = skill["ActiveSkill"]
        types = {t["Id"] for t in active["ActiveSkillTypes"]} if active else set()
        properties = []

        if main is None:
            if cost and "," not in cost and cost_types == "Mana":
                properties.append(("Cost", f"{cost} Mana"))
            cooldown = self._skill_value(data, "cooldown")
            if cooldown:
                properties.append(("Cooldown Time", f"{cooldown} sec"))
            # Attacks use the weapon's speed, and the game shows no cast time for them
            if "Triggered" not in types and "Attack" not in types and not skill["IsSupport"]:
                cast_time = data.get("cast_time")
                properties.append(("Cast Time", f"{cast_time} sec" if cast_time else "Instant"))

        crit = data.get("static_critical_strike_chance")
        if crit:
            if main is not None:
                # Other stat sets of a skill add to the chance of the first one
                crit = "{0:n}".format(
                    float(crit) + float(main.get("static_critical_strike_chance", 0))
                )
            properties.append(("Critical Hit Chance", f"{crit}%"))
        if "Attack" in types and (main is None or stat_set["UseSetAttackMulti"]):
            multiplier = self._skill_value(data, "damage_multiplier")
            if multiplier:
                properties.append(("Attack Damage", f"{multiplier}% of base"))

        lines = ["{{c|gemproperty|%s:}} {{c|value|%s}}" % p for p in properties]
        if main is None and data.get("gem_description"):
            lines.append("{{c|gemdesc|%s}}" % data["gem_description"])
        if data.get("stat_text"):
            lines.append(data["stat_text"])
        if not lines or any("[DNT" in line for line in lines):
            return None

        if stat_set["Label"]:
            # Not shown in the game either
            if stat_set["Label"]["Id"] == "Hidden":
                return None
            name = stat_set["Label"]["Text"]
        else:
            name = data.get("active_skill_name")
        name = command_name or name
        # Without a name it is an internal helper skill
        if not name:
            return None
        return self._section_heading(name) + "<br>".join(lines)

    def _skill_gem_type(self, infobox: OrderedDict, base_item_type, skill_gem, gem_type):
        name = gem_type["Name"]
        if "[DNT" in name:
            return False
        if skill_gem["IsVaalVariant"]:
            infobox["is_vaal_skill_gem"] = True
            if gem_type["ItemColor"] != constants.GEM_STYLES.DEFAULT:
                return False
        if skill_gem["VaalVariant_BaseItemType"]:
            infobox["vaal_variant_id"] = skill_gem["VaalVariant_BaseItemType"]["Id"]
        if name:
            infobox["name"] = name
            infobox["base_item_id"] = infobox.pop("metadata_id")

        # SkillGems.dat
        attr_map = {
            "strength": skill_gem["StrengthRequirementPercent"],
            "dexterity": skill_gem["DexterityRequirementPercent"],
            "intelligence": skill_gem["IntelligenceRequirementPercent"],
        }
        try:
            attr_weight = 100 / (
                attr_map["strength"] + attr_map["dexterity"] + attr_map["intelligence"]
            )
        except ZeroDivisionError:
            attr_weight = 1
        for k, v in attr_map.items():
            percent = math.floor(v * attr_weight)
            if percent > 0:
                infobox[k + "_percent"] = percent

        infobox["gem_tags"] = parser.strip_keywords(
            ", ".join([gt["Name"] for gt in gem_type["GemTags"] if gt["Name"]])
        )

        infobox["gem_tier"] = skill_gem["CraftingLevel"]

        ge = gem_type["GrantedEffect"]

        infobox["skill_id"] = ge["Id"]
        additional = gem_type["AdditionalGrantedEffects"]
        if additional:
            infobox["additional_skill_ids"] = ", ".join(a["Id"] for a in additional)

        max_level = 20

        # Active skills descriptions come from ActiveSkill.dat
        if ge["IsSupport"]:
            max_level = 1

            if "SkillGem" not in self.rr["SupportGems.dat64"].index:
                self.rr["SupportGems.dat64"].build_index("SkillGem")

            try:
                supportGem = self.rr["SupportGems.dat64"].index["SkillGem"][skill_gem.rowid]
            except KeyError:
                return False

            infobox["support_gem_category"] = ", ".join(f["Text"] for f in supportGem["Family"])

            if supportGem["FlavourText"]:
                infobox["flavour_text"] = parser.parse_and_handle_description_tags(
                    rr=self.rr,
                    text=supportGem["FlavourText"]["Text"],
                )

            # Only lineage supports have required level
            if supportGem["IsLineage"]:
                infobox["required_level"] = skill_gem["MinLevelReq"]
            else:
                infobox.pop("required_level")
                infobox.pop("drop_level")

            if gem_type["SupportText"]:
                infobox["gem_description"] = parser.process_keywords(gem_type["SupportText"])

        # Some gems of the Djinns are only a command, and show the skill the minion uses for it
        minion_skill = self._command_minion_skill(ge)
        main_skill = minion_skill or ge
        minion_levels = self._minion_levels() if minion_skill else None

        primary = OrderedDict()
        self._skill(
            gra_eff=main_skill,
            infobox=primary,
            parsed_args=self._parsed_args,
            msg_name=base_item_type["Name"],
            max_level=max_level,
            skill_gem=skill_gem,
            minion_levels=minion_levels,
            command=ge if minion_skill else None,
        )

        # Module:Skill counts the levels itself and fails if max_level is given
        primary.pop("max_level", None)

        self._add_unnamed_skills(primary, additional)

        for k, v in primary.items():
            infobox[k] = v

        # On some gems, such as crossbow ammunition, the effect belongs to an additional skill
        alt_quality = [self._alt_quality_text(skill) for skill in [main_skill, *(additional or [])]]
        alt_quality = list(OrderedDict.fromkeys(text for text in alt_quality if text))
        if alt_quality and base_item_type["Id"] not in self._NO_ALT_QUALITY_BY_ID:
            infobox["advanced_thaumaturgy_stat_text"] = "<br>".join(alt_quality)

        self._add_skill_sections(infobox, main_skill, additional, minion_levels)

        # Placeholder texts of unfinished gems
        if any("[DNT" in str(infobox.get(k, "")) for k in ("gem_description", "stat_text")):
            return False

        return True

    # Since 1.0 the basic skills of these items are display only implicits instead of being
    # listed in ItemInherentSkills.dat
    _DISPLAY_IMPLICIT_SKILLS = {
        "ShieldImplicitDisplayRaiseShield1": "ShieldBlockPlayer",
        "BucklerImplicitDisplayParry1": "ParryPlayer",
        "SpearImplicitDisplaySpearThrow1": "SpearThrowPlayer",
        "TrapImplicitDisplayShrapnelTrap1": "ShrapnelTrapPlayer",
    }

    def _type_inherent_skill(self, infobox, base_item_type):
        if "BaseItemType" not in self.rr["ItemInherentSkills.dat64"].index:
            self.rr["ItemInherentSkills.dat64"].build_index("BaseItemType")

        skills = [
            self._DISPLAY_IMPLICIT_SKILLS[mod["Id"]]
            for mod in base_item_type["Implicit_Mods"]
            if mod["Id"] in self._DISPLAY_IMPLICIT_SKILLS
        ]

        # Most items have no row, in which case the index has no match
        try:
            rows = list(
                self.rr["ItemInherentSkills.dat64"].index["BaseItemType"][base_item_type.rowid]
            )
        except KeyError:
            rows = []
        for row in rows:
            # Several skills in one row are a pool the item rolls one skill from, like Lament
            # Amulet's "Grants <Random Persistent Buff skill>". The implicit text says so, and
            # listing every skill would show them all as granted.
            if len(row["SkillsGranted"]) > 1:
                continue
            for skill in row["SkillsGranted"]:
                skills.append(skill["GemEffects"][0]["GrantedEffect"]["Id"])

        for i, skill_id in enumerate(skills, start=1):
            infobox[f"inherent_skill{i}_id"] = skill_id
            # Level 0 by default
            if skill_id in self._DISPLAY_IMPLICIT_SKILLS.values():
                infobox[f"inherent_skill{i}_min_level"] = 0
                infobox[f"inherent_skill{i}_max_level"] = 0

        return True

    def _type_level(self, infobox, base_item_type):
        if base_item_type["Id"] in self._REQUIRED_LEVEL_BY_ID:
            infobox["required_level"] = self._REQUIRED_LEVEL_BY_ID[base_item_type["Id"]]
        else:
            infobox["required_level"] = base_item_type["DropLevel"]
        return True

    _type_attribute = _type_factory(
        data_file="AttributeRequirements.dat64",
        data_mapping=(
            (
                "ReqStr",
                {
                    "template": "required_strength",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "ReqDex",
                {
                    "template": "required_dexterity",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "ReqInt",
                {
                    "template": "required_intelligence",
                    "condition": lambda v: v > 0,
                },
            ),
        ),
        fail_condition=True,
    )

    _type_armour = _type_factory(
        data_file="ArmourTypes.dat64",
        data_mapping=(
            (
                "Armour",
                {
                    "template": "armour_min",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "Armour",
                {
                    "template": "armour_max",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "Evasion",
                {
                    "template": "evasion_min",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "Evasion",
                {
                    "template": "evasion_max",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "EnergyShield",
                {
                    "template": "energy_shield_min",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "EnergyShield",
                {
                    "template": "energy_shield_max",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "Ward",
                {
                    "template": "ward_min",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "Ward",
                {
                    "template": "ward_max",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "IncreasedMovementSpeed",
                {
                    "template": "movement_speed",
                    "condition": lambda v: v != 0,
                    "format": lambda v: f"{v / 100:n}",
                },
            ),
        ),
    )

    _type_shield = _type_factory(
        data_file="ShieldTypes.dat64",
        data_mapping=(
            (
                "Block",
                {
                    "template": "block",
                },
            ),
        ),
    )

    def _apply_flask_buffs(self, infobox, base_item_type, flasks):
        for buff in flasks["UtilityBuff"]:
            stats = [s["Id"] for s in buff["BuffDefinition"]["StatsKeys"]] + [
                s["Id"] for s in buff["BuffDefinition"]["GrantedFlags"]
            ]
            values = buff["StatValues"] + [1 for _ in buff["BuffDefinition"]["GrantedFlags"]]
            tr = self.tc["stat_descriptions.csd"].get_translation(
                stats,
                values,
                full_result=True,
                lang=self._language,
            )
            infobox["buff_stat_text"] = parser.process_keywords(
                self._format_lines([parser.make_inter_wiki_links(line) for line in tr.lines])
            )

    _type_flask = _type_factory(
        data_file="Flasks.dat64",
        data_mapping=(
            (
                "LifePerUse",
                {
                    "template": "flask_life",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "ManaPerUse",
                {
                    "template": "flask_mana",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "RecoveryTime",
                {
                    "template": "flask_duration",
                    "condition": lambda v: v > 0,
                    "format": lambda v: f"{v / 10:n}",
                },
            ),
            # PoE2 1.0 removed Flasks.BuffDefinition (replaced by a GrantedEffect key into
            # GrantedEffectsPerLevel), so buff_id is no longer exported for flasks.
        ),
        function=_apply_flask_buffs,
    )

    _type_flask_charges = _type_factory(
        data_file="ComponentCharges.dat64",
        index_column="BaseItemTypesKey",
        row_index="Id",
        data_mapping=(
            (
                "MaxCharges",
                {
                    "template": "charges_max",
                },
            ),
            (
                "PerCharge",
                {
                    "template": "charges_per_use",
                },
            ),
        ),
    )

    _type_weapon = _type_factory(
        data_file="WeaponTypes.dat64",
        data_mapping=(
            (
                "Critical",
                {
                    "template": "critical_strike_chance",
                    "format": lambda v: f"{v / 100:n}",
                },
            ),
            (
                "Speed",
                {
                    "template": "attack_speed",
                    "format": lambda v: f"{round(1000 / v, 2):n}",
                },
            ),
            (
                "DamageMin",
                {
                    "template": "physical_damage_min",
                },
            ),
            (
                "DamageMax",
                {
                    "template": "physical_damage_max",
                },
            ),
            (
                "RangeMax",
                {
                    "template": "weapon_range",
                    "format": lambda v: f"{v / 10:n}",
                },
            ),
            (
                "ReloadTime",
                {
                    "template": "reload_time",
                    "condition": lambda v: v > 0,
                    "format": lambda v: f"{v / 1000:n}",
                },
            ),
        ),
    )

    _type_spirit = _type_factory(
        data_file="ItemSpirit.dat64",
        data_mapping=(
            (
                "SpiritGranted",
                {
                    "template": "spirit",
                    "condition": lambda v: v > 0,
                },
            ),
        ),
        fail_condition=True,
    )

    _type_quest_item = _type_factory(
        data_file="QuestItems.dat64",
        data_mapping=(
            (
                "HelpText",
                {
                    "template": "help_text",
                    "condition": lambda v: v,
                    "format": lambda v: parser.process_keywords(v["Text"]),
                },
            ),
            (
                "Description",
                {
                    "template": "description",
                    "condition": lambda v: v,
                    "format": lambda v: parser.process_keywords(v["Text"]),
                },
            ),
        ),
    )

    def _currency_extra(self, infobox, base_item_type, currency):
        if infobox.get("description"):
            infobox["description"] = parser.process_keywords(
                parser.parse_and_handle_description_tags(
                    rr=self.rr,
                    text=infobox["description"],
                )
            )
        if infobox.get("help_text"):
            infobox["help_text"] = parser.process_keywords(
                parser.parse_and_handle_description_tags(
                    rr=self.rr,
                    text=infobox["help_text"],
                )
            )

        return True

    _type_currency = _type_factory(
        data_file="CurrencyItems.dat64",
        data_mapping=(
            (
                "StackSize",
                {
                    "template": "stack_size",
                    "condition": None,
                },
            ),
            (
                "Description",
                {
                    "template": "description",
                    "condition": lambda v: v,
                },
            ),
            (
                "Directions",
                {
                    "template": "help_text",
                    "condition": lambda v: v,
                },
            ),
            (
                "CurrencyTab_StackSize",
                {
                    "template": "stack_size_currency_tab",
                    "condition": lambda v: v > 0,
                },
            ),
        ),
        function=_currency_extra,
        fail_condition=True,
    )

    _type_tiered_currency = _type_factory(
        data_file="TieredCurrency.dat64",
        data_mapping=(
            (
                "MinimumModLevel",
                {
                    "template": "crafting_mod_level_min",
                    "condition": lambda v: v,
                },
            ),
        ),
        fail_condition=True,
        skip_warning=True,
    )

    def _type_map_extra(self, infobox, base_item_type, waystone):
        if "Tier" not in self.rr["MapTiers.dat64"].index:
            self.rr["MapTiers.dat64"].build_index("Tier")

        for map_tier in self.rr["MapTiers.dat64"]:
            if map_tier["Tier"] == waystone["Tier"]:
                infobox["map_area_level"] = map_tier["Level"]
                break

        return True

    _type_map = _type_factory(
        data_file="Maps.dat64",
        data_mapping=(
            (
                "Tier",
                {
                    "template": "map_tier",
                },
            ),
        ),
        function=_type_map_extra,
    )

    def _type_essence_extra(self, infobox, base_item_type, essence):
        if "Essence" not in self.rr["EssenceMods.dat64"].index:
            self.rr["EssenceMods.dat64"].build_index("Essence")

        essence_mods = self.rr["EssenceMods.dat64"].index["Essence"][essence]
        if len(essence_mods) == 0:
            return True

        results = []
        for mod in essence_mods:
            target = parser.process_keywords(mod["TargetItemCategory"]["Text"])
            desc = mod["Text"]

            # Extract from Mod or DisplayMod if no explicit text
            if not desc:
                for mod_key in ("Mod", "DisplayMod"):
                    if mod[mod_key]:
                        stats = self._get_stats(mod=mod[mod_key])
                        desc = "<br>".join(stats)
                        break

            results.append((target, parser.process_keywords(desc)))

        # Append results to infobox
        for target, desc in results:
            infobox["description"] += f"<br>{target}: {desc}"

        return True

    _type_essence = _type_factory(
        data_file="Essences.dat64",
        data_mapping=(
            (
                "MonsterMod",
                {
                    "template": "essence_monster_modifier_ids",
                    "condition": lambda v: v,
                    "format": lambda v: v["Id"],
                },
            ),
        ),
        function=_type_essence_extra,
        fail_condition=True,
        skip_warning=True,
    )

    _type_liquid_emotion = _type_factory(
        data_file="BlightCraftingItems.dat64",
        data_mapping=(
            (
                "Tier",
                {
                    "template": "liquid_emotion_tier",
                },
            ),
            (
                "EnchantedMod",
                {
                    "template": "liquid_emotion_mod",
                    "condition": lambda v: v,
                    "format": lambda v: v["Id"],
                },
            ),
        ),
        fail_condition=True,
        skip_warning=True,
    )

    # Mods on time-lost jewels apply to the passive skills around them
    _RADIUS_JEWEL_STRINGS = {
        1: "ModStatJewelAddToSmall",
        2: "ModStatJewelAddToNotable",
    }

    def _type_liquid_emotion_jewels(self, infobox, base_item_type):
        for row in self.rr["LiquidEmotionOutcomes.dat64"]:
            if row["BaseItemType"].rowid != base_item_type.rowid:
                continue

            # Same order as in game
            lines = []
            for jewel in ("Ruby", "Sapphire", "Emerald", "Diamond"):
                for affix in ("Prefix", "Suffix"):
                    mod = row[f"{jewel}{affix}"]
                    if mod is None:
                        continue
                    text = "<br>".join(self._get_stats(mod=mod))
                    radius = self._RADIUS_JEWEL_STRINGS.get(mod["RadiusJewelType"])
                    if radius:
                        template = self.rr["ClientStrings.dat64"].index["Id"][radius]["Text"]
                        text = template.format(text)
                    lines.append(f"{jewel} {affix}: {text}")

            if lines:
                infobox["description"] += "<br><br>" + parser.process_keywords("<br>".join(lines))

        return True

    _type_abyss_bones = _type_factory(
        data_file="AbyssBenchTicketTypes.dat64",
        data_mapping=(
            (
                "MinimumModLevel",
                {
                    "template": "crafting_mod_level_min",
                    "condition": lambda v: v,
                },
            ),
            (
                "MaximumItemLevel",
                {
                    "template": "crafting_item_level_max",
                    "condition": lambda v: v,
                },
            ),
        ),
        fail_condition=True,
        skip_warning=True,
    )

    def _type_forgemark(self, infobox, base_item_type):
        for row in self.rr["ConquerorsCurrencyTypes.dat64"]:
            # Rows with Key1 are Bloodmarks, which do not use these limits
            if row["Key0"] != base_item_type.rowid or row["Key1"] is not None:
                continue
            # These columns are not named in the schema yet
            if row["Unknown1"]:
                infobox["crafting_mod_level_min"] = row["Unknown1"]
            if row["Unknown0"]:
                infobox["crafting_item_level_max"] = row["Unknown0"]

        return True

    def _type_soulcore_extra(self, infobox, base_item_type, soulcore):
        # Some have extra desc that is not in game
        if infobox.get("description"):
            infobox.pop("description")

        results = OrderedDict(
            (
                ("generic", []),
                ("bonded", []),
            )
        )

        # Stats
        if "SoulCore" not in self.rr["SoulCoreStats.dat64"].index:
            self.rr["SoulCoreStats.dat64"].build_index("SoulCore")

        for sc in self.rr["SoulCoreStats.dat64"].index["SoulCore"][soulcore]:
            if sc["StatCategory"]["Display"]:
                target = sc["StatCategory"]["Display"]
            else:  # Unsure if this is that or something else
                target = sc["StatCategory"]["TargetItemClasses"][0]["Name"]

            def get_stats(stats, values):
                stats = [s["Id"] for s in stats]
                values = values
                return "<br>".join(
                    self._get_stats(
                        stats=stats, values=values, translation_file="stat_descriptions.csd"
                    )
                )

            # Get stats
            if sc["Stats"]:
                results["generic"].append([target, get_stats(sc["Stats"], sc["StatsValues"])])
            if sc["BondedStats"]:
                results["bonded"].append(
                    [target, get_stats(sc["BondedStats"], sc["BondedStatsValues"])]
                )

        # Join stats into one string
        for key, value in results.items():
            if value:
                results[key] = parser.process_keywords(
                    "<br>".join(f"{target}: {desc}" for target, desc in value)
                )

        # Finish
        parts = []
        if results["generic"]:
            parts.append(results["generic"])
        if results["bonded"]:
            parts.append("Bonded:<br>" + results["bonded"])

        if results["generic"]:
            infobox["augment_stat_text"] = results["generic"]
        if results["bonded"]:
            infobox["augment_stat_text_bonded"] = results["bonded"]

        return True

    _type_soulcore = _type_factory(
        data_file="SoulCores.dat64",
        data_mapping=(
            (
                "RequiredLevel",
                {
                    "template": "required_level",
                    "condition": lambda v: v > 0,
                },
            ),
            (
                "Limit",
                {
                    "template": "augment_limit",
                    "condition": lambda v: v,
                    "format": lambda v: (
                        parser.process_keywords(v["Text"].format(v["Limit"]))
                        if v["Text"]
                        else v["Limit"]
                    ),
                },
            ),
            (
                "Type",
                {
                    "template": "augment_type_id",
                    "conditon": lambda v: v,
                    "format": lambda v: v["Id"],
                },
            ),
            (
                "Type",
                {
                    "template": "augment_type",
                    "conditon": lambda v: v,
                    "format": lambda v: parser.strip_keywords(v["Name"]),
                },
            ),
        ),
        function=_type_soulcore_extra,
    )

    def _type_uncutgem(self, infobox, base_item_type):
        class_id = base_item_type["ItemClass"]["Id"]
        if class_id == "UncutSkillGemStackable":
            if "Quest" in base_item_type["Id"]:
                desc_text = "SkillGemBlueTextNoLevel"
            else:
                desc_text = "SkillGemBlueText"
            help_text = "ItemDescriptionUncutSkillGem"
        elif class_id == "UncutSupportGemStackable":
            desc_text = "SupportGemBlueTextNoLevel"
            help_text = "ItemDescriptionUncutSupportGem"
        elif class_id == "UncutReservationGemStackable":
            desc_text = "PersistentBuffSkillGemBlueText"
            help_text = "ItemDescriptionUncutBuffGem"

        infobox["help_text"] = self.rr["ClientStrings.dat64"].index["Id"][help_text]["Text"]
        infobox["description"] = (
            self.rr["ClientStrings.dat64"].index["Id"][desc_text]["Text"].replace("{0}", "#")
        )

        return True

    """
    This defines the expected data elements for an item class.
    """
    _cls_map = {
        # Jewellery
        "Amulet": (_type_inherent_skill, _type_level),
        "Ring": (_type_inherent_skill, _type_level),
        "Belt": (_type_inherent_skill, _type_level),
        # Armour types
        "Gloves": (_type_inherent_skill, _type_level, _type_attribute, _type_armour),
        "Boots": (_type_inherent_skill, _type_level, _type_attribute, _type_armour),
        "Body Armour": (_type_inherent_skill, _type_level, _type_attribute, _type_armour),
        "Helmet": (_type_inherent_skill, _type_level, _type_attribute, _type_armour),
        "Shield": (_type_inherent_skill, _type_level, _type_attribute, _type_armour, _type_shield),
        "TowerShield": (
            _type_inherent_skill,
            _type_level,
            _type_attribute,
            _type_armour,
            _type_shield,
        ),
        "Targe": (
            _type_inherent_skill,
            _type_level,
            _type_attribute,
            _type_armour,
            _type_shield,
        ),
        "CrestShield": (
            _type_inherent_skill,
            _type_level,
            _type_attribute,
            _type_armour,
            _type_shield,
        ),
        "Buckler": (_type_inherent_skill, _type_level, _type_attribute, _type_armour, _type_shield),
        "Focus": (_type_inherent_skill, _type_level, _type_attribute, _type_armour),
        # Martial weapons
        "Claw": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Dagger": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "One Hand Sword": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "One Hand Axe": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "One Hand Mace": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Bow": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Two Hand Sword": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Two Hand Axe": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Two Hand Mace": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Talisman": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "FishingRod": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Warstaff": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Spear": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Crossbow": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Flail": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        "Quiver": (_type_inherent_skill, _type_level),
        # Caster weapons
        "Sceptre": (_type_inherent_skill, _type_level, _type_attribute, _type_spirit),
        "Wand": (_type_inherent_skill, _type_level, _type_attribute),
        "Staff": (_type_inherent_skill, _type_level, _type_attribute),
        "TrapTool": (_type_inherent_skill, _type_level, _type_attribute, _type_weapon),
        # Flasks
        "LifeFlask": (_type_level, _type_flask, _type_flask_charges),
        "ManaFlask": (_type_level, _type_flask, _type_flask_charges),
        "UtilityFlask": (_type_level, _type_flask, _type_flask_charges),  # Aka charm
        # Gems
        "Active Skill Gem": (_skill_gem,),
        "Support Skill Gem": (
            _type_level,
            _skill_gem,
        ),
        "Meta Skill Gem": (_skill_gem,),
        # Uncut gems
        "UncutSkillGemStackable": (_type_uncutgem,),
        "UncutSupportGemStackable": (_type_uncutgem,),
        "UncutReservationGemStackable": (_type_uncutgem,),
        # Currency-like items
        "Currency": (_type_currency,),
        "StackableCurrency": (
            _type_currency,
            _type_tiered_currency,
            _type_essence,
            _type_liquid_emotion,
            _type_liquid_emotion_jewels,
            _type_abyss_bones,
            _type_forgemark,
        ),
        "SoulCore": (
            _type_currency,
            _type_soulcore,
        ),
        "Omen": (_type_currency,),
        "IncubatorStackable": (_type_currency,),
        "BrequelFruit": (_type_currency,),
        "DivinationCard": (_type_currency,),
        # Misc
        "Map": (_type_map,),  # Aka waystone
        "MapFragment": (_type_currency,),
        "TowerAugmentation": (),  # Aka tablets
        "Breachstone": (_type_currency,),
        "ExpeditionLogbook": (),
        "PinnacleKey": (),
        "PinnacleKeyStackable": (_type_currency,),
        "AtlasCurrency": (_type_currency,),
        "Expedition2Logbooks": (_type_currency,),
        "QuestItem": (_type_quest_item,),
        "UltimatumKey": (),
        # Sanctum
        "ItemisedSanctum": (),  # Aka trial coins
        "Relic": (),
        # Other
        "InstanceLocalItem": (_type_currency,),
    }

    _conflict_active_skill_gems_map = {
        "Metadata/Items/Gems/SkillGemArcticArmour": True,
        "Metadata/Items/Gems/SkillGemPhaseRun": True,
        "Metadata/Items/Gems/SkillGemLightningTendrils": True,
    }

    def _conflict_active_skill_gems(self, infobox, base_item_type, rr, language):
        appendix = self._conflict_active_skill_gems_map.get(base_item_type["Id"])
        if appendix is None:
            return
        else:
            return base_item_type["Name"]

    def _conflict_quest_items(self, infobox, base_item_type, rr, language):
        qid = base_item_type["Id"].replace("Metadata/Items/QuestItems/Gallows/", "")

        # Map fragments from Act 4
        if qid.startswith("Act4/MapFragment"):
            qid = qid[-1]
            return "%s (%s)" % (
                base_item_type["Name"],
                self._LANG[language]["of"] % (qid, 4),
            )

        return

    def _conflict_map_fragments(self, infobox, base_item_type, rr, language):
        return base_item_type["Name"]

    def _conflict_divination_card(self, infobox, base_item_type, rr, language):
        return base_item_type["Name"]

    def _conflict_misc_map_item(self, infobox, base_item_type, rr, language):
        return base_item_type["Name"]

    _conflict_resolver_map = {
        "Active Skill Gem": _conflict_active_skill_gems,
        "QuestItem": _conflict_quest_items,
        "MapFragment": _conflict_map_fragments,
        "DivinationCard": _conflict_divination_card,
        "MiscMapItem": _conflict_misc_map_item,
    }

    def _process_purchase_costs(self, source, infobox):
        for rarity in constants.RARITY:
            if rarity.id >= 5:
                break
            # for i, (item, cost) in enumerate(
            #         source[rarity.name_lower.title() + 'Purchase'],
            #         start=1):
            #     prefix = 'purchase_cost_%s%s' % (rarity.name_lower, i)
            #     infobox[prefix + '_name'] = item['Name']
            #     infobox[prefix + '_amount'] = cost

    def by_rowid(self, parsed_args):
        return self._export(
            parsed_args,
            self.rr["BaseItemTypes.dat64"][parsed_args.start : parsed_args.end],
        )

    def by_id(self, parsed_args):
        return self._export(
            parsed_args, self._item_column_index_filter(column_id="Id", arg_list=parsed_args.id)
        )

    def by_name(self, parsed_args):
        return self._export(
            parsed_args, self._item_column_index_filter(column_id="Name", arg_list=parsed_args.name)
        )

    def by_filter(self, parsed_args):
        if parsed_args.re_name:
            parsed_args.re_name = re.compile(parsed_args.re_name, flags=re.UNICODE)
        if parsed_args.re_id:
            parsed_args.re_id = re.compile(parsed_args.re_id, flags=re.UNICODE)

        items = []
        for item in self.rr["BaseItemTypes.dat64"]:
            if parsed_args.re_name and not parsed_args.re_name.search(item["Name"]):
                continue
            if parsed_args.re_id and not parsed_args.re_id.search(item["Id"]):
                continue
            items.append(item)

        class_ids = self._parse_class_filter(parsed_args)
        if class_ids:
            items = [item for item in items if item["ItemClassesKey"]["Id"] in class_ids]

        return self._export(parsed_args, items)

    def _parse_class_filter(self, parsed_args):
        if parsed_args.item_class_id:
            return [
                self.rr["ItemClasses.dat64"].index["Id"][cls]["Id"]
                for cls in parsed_args.item_class_id
            ]
        elif parsed_args.item_class:
            self.rr["ItemClasses.dat64"].build_index("Name")
            return [
                self.rr["ItemClasses.dat64"].index["Name"][cls][0]["Id"]
                for cls in parsed_args.item_class
            ]
        else:
            return []

    def _process_base_item_type(self, base_item_type, infobox):
        m_id = base_item_type["Id"]

        infobox["rarity_id"] = "normal"

        # BaseItemTypes.dat
        infobox["name"] = base_item_type["Name"]
        infobox["class_id"] = base_item_type["ItemClass"]["Id"]
        infobox["size_x"] = base_item_type["Width"]
        infobox["size_y"] = base_item_type["Height"]
        if base_item_type["FlavourText"]:
            infobox["flavour_text"] = parser.parse_and_handle_description_tags(
                rr=self.rr,
                text=base_item_type["FlavourText"]["Text"],
            )

        if base_item_type["ItemClass"]["Id"] not in self._IGNORE_DROP_LEVEL_CLASSES:
            if base_item_type["Id"] in self._DROP_LEVEL_BY_ID:
                infobox["drop_level"] = self._DROP_LEVEL_BY_ID[base_item_type["Id"]]
            else:
                infobox["drop_level"] = base_item_type["DropLevel"]

        base_ot = ITFile(parent_or_file_system=self.file_system)
        base_ot.read(self.file_system.get_file(base_item_type["InheritsFrom"] + ".it"))
        try:
            ot = self.it[m_id + ".it"]
        except FileNotFoundError:
            # If we couldn't find an ot for the specific item, use the base ot.
            ot = base_ot
        else:
            # If we did find an ot for the specific item, use it and add things from the base to it.
            ot.merge(base_ot)

        if "enable_rarity" in ot["Mods"]:
            infobox["drop_rarities_ids"] = ", ".join(ot["Mods"]["enable_rarity"])

        tags = [t["Id"] for t in base_item_type["TagsKeys"]]
        infobox["tags"] = ", ".join(tags + list(ot["Base"]["tag"]))
        infobox["metadata_id"] = m_id

        description = ot["Stack"].get("function_text")
        if description:
            infobox["description"] = parser.process_keywords(
                self.rr["ClientStrings.dat64"].index["Id"][description]["Text"]
            )

        help_text = ot["Base"].get("description_text")
        if help_text:
            infobox["help_text"] = parser.process_keywords(
                "<br>".join(
                    self.rr["ClientStrings.dat64"].index["Id"][help_text]["Text"].splitlines()
                )
            )

        # The off-hand parry of one hand swords is not a default part of the weapon
        implicits = [
            mod["Id"]
            for mod in base_item_type["Implicit_Mods"]
            if mod["Id"] != "SwordImplicitDisplayOffHandParry1"
        ]

        # Belts have 2 charm slots unless they come with their own implicit for it
        if base_item_type["ItemClass"]["Id"] == "Belt" and not any(
            mod_id.startswith("BeltImplicitCharmSlots") for mod_id in implicits
        ):
            implicits.insert(0, "BeltImplicitCharmSlots2")

        for i, mod_id in enumerate(implicits):
            infobox["implicit%s" % (i + 1)] = mod_id

    def _process_name_conflicts(self, infobox, base_item_type, language):
        rr = self.rr2 if language != self._language else self.rr
        # Get the base item of other language
        base_item_type = rr["BaseItemTypes.dat64"][base_item_type.rowid]

        name = infobox.get("name", base_item_type["Name"])
        cls_id = base_item_type["ItemClass"]["Id"]
        m_id = base_item_type["Id"]
        override = self._NAME_OVERRIDE_BY_ID[language].get(m_id)
        override_2 = self._NAME_OVERRIDE_BY_ID_2[language].get(m_id)
        appendix = self._NAME_APPENDIX_BY_ID[language].get(m_id)

        if override is not None:
            name = override
            infobox["inventory_icon"] = name
        if override_2 is not None:
            name = override_2
            infobox["name"] = name
        if appendix is not None:
            name += appendix
            if appendix != "":
                infobox["inventory_icon"] = name
        else:
            items = [
                item
                for item in rr["BaseItemTypes.dat64"].index["Name"][name]
                if not self._in_skip_list(item)
            ]
            if len(items) > 1:
                resolver = self._conflict_resolver_map.get(cls_id)
                if resolver:
                    name = resolver(self, infobox, base_item_type, rr, language)
                    if name is None:
                        console(
                            'Unresolved ambiguous item "%s" with name "%s". Skipping'
                            % (m_id, infobox["name"]),
                            msg=Msg.warning,
                        )
                        return
                    console(
                        'Name conflict resolved for item "%s" with name "%s": "%s"'
                        % (m_id, infobox["name"], name),
                        msg=Msg.warning,
                    )
                else:
                    console(
                        'Unresolved ambiguous item "%s" with name "%s". Skipping'
                        % (m_id, infobox["name"]),
                        msg=Msg.warning,
                    )
                    console(
                        'No name conflict handler defined for item class ID "%s"' % cls_id,
                        msg=Msg.warning,
                    )
                    return

        if m_id in self._FORCE_INVENTORY_ICON_BY_ID:
            infobox["inventory_icon"] = self._FORCE_INVENTORY_ICON_BY_ID.get(m_id)

        return name

    def _export(self, parsed_args, items):
        self._parsed_args = parsed_args
        console("Found %s items. Removing disabled items..." % len(items))
        items = [
            base_item_type for base_item_type in items if not self._in_skip_list(base_item_type)
        ]
        console("%s items left for processing." % len(items))

        console("Loading additional files - this may take a while...")
        self._image_init(parsed_args)

        r = ExporterResult()
        self.rr["BaseItemTypes.dat64"].build_index("Name")

        if self._language != "English" and parsed_args.english_file_link:
            self.rr2["BaseItemTypes.dat64"].build_index("Name")

        console("Processing item information...")
        self.num_processed = 0

        for base_item_type in items:
            if "[DNT" in base_item_type["Name"] or "[UNUSED" in base_item_type["Name"]:
                continue

            # Disable "Runemastered" items for now, but not gems such as Runeforged Blades
            if (
                base_item_type["Name"].startswith(("Runemastered", "Runeforged"))
                and "Skill Gem" not in base_item_type["ItemClass"]["Id"]
            ):
                continue

            name = base_item_type["Name"]
            cls_id = base_item_type["ItemClass"]["Id"]
            m_id = base_item_type["Id"]

            self._print_item_rowid(len(items), base_item_type)

            infobox = OrderedDict()
            self._process_base_item_type(base_item_type, infobox)
            self._process_purchase_costs(base_item_type, infobox)

            funcs = self._cls_map.get(cls_id)
            infoboxes = [infobox]
            if funcs:
                for f in funcs:
                    next_infoboxes = []
                    for item in infoboxes:
                        result = f(self, item, base_item_type)
                        if result is False:
                            console(
                                f'Required extra info for item "{name}" with class id '
                                f'"{cls_id}" not found. Skipping.',
                                msg=Msg.warning,
                            )
                            break
                        elif result is True:
                            # normal function - modified the infobox dict
                            next_infoboxes.append(item)
                        else:
                            next_infoboxes.extend(result)
                    infoboxes = next_infoboxes

            for infobox in infoboxes:
                # handle items with duplicate name entries
                page = self._process_name_conflicts(infobox, base_item_type, self._language)
                if page is None:
                    continue
                if self._language != "English" and parsed_args.english_file_link:
                    icon = self._process_name_conflicts(infobox, base_item_type, "English")
                    if cls_id == "DivinationCard":
                        key = "card_art"
                    else:
                        key = "inventory_icon"

                    if icon:
                        infobox[key] = icon
                    else:
                        infobox[key] = self.rr2["BaseItemTypes.dat64"][base_item_type.rowid]["Name"]

                # putting this last since it's usually manually added
                if m_id in self._DROP_DISABLED_ITEMS_BY_ID:
                    infobox["drop_enabled"] = False

                inventory_icon = infobox.get("inventory_icon") or page
                if ":" in inventory_icon:
                    infobox["inventory_icon"] = inventory_icon.replace(":", "")

                cond = ItemWikiCondition(
                    data=infobox,
                    cmdargs=parsed_args,
                )

                wiki_page = [
                    {
                        "page": page,
                        "condition": cond,
                    }
                ]

                r.add_result(
                    text=cond,
                    out_file="item_%s.txt" % page,
                    wiki_page=wiki_page,
                    wiki_message="Item exporter",
                )

                if parsed_args.store_images:
                    ddsfile = base_item_type["ItemVisualIdentity"]["DDSFile"]
                    if not ddsfile:
                        warnings.warn(
                            'Missing 2d art inventory icon for item "%s"' % base_item_type["Name"]
                        )
                        continue

                    self._write_dds(
                        data=self.file_system.get_file(ddsfile),
                        out_path=os.path.join(
                            self._img_path,
                            (infobox.get("inventory_icon") or page) + " inventory icon.dds",
                        ),
                        parsed_args=parsed_args,
                        process=self._get_icon_process(infobox, base_item_type),
                    )

                infobox.pop("gem_style", None)

        return r

    def _resize_icon(self, img: Image):
        max_dimension = max(img.size)
        if max_dimension > self._ICON_MAX_DIMENSION:
            scale = self._ICON_MAX_DIMENSION / max_dimension
            return img.resize(
                (int(img.size[0] * scale), int(img.size[1] * scale)), Image.Resampling.LANCZOS
            )
        return img

    def _get_icon_process(self, infobox: dict[str, str], base_item_type):
        comp = base_item_type["ItemVisualIdentityKey"]["Composition"]
        if comp == constants.ITEM_VISUAL_COMPOSITIONS.FLASK:

            def flask_icon_process(img: Image):
                layer1 = img.crop((105, 0, 210, 212))
                layer2 = img.crop((210, 0, 315, 212))
                layer3 = img.crop((0, 0, 105, 212))
                ico = Image.alpha_composite(layer1, Image.alpha_composite(layer2, layer3))
                ico = self._resize_icon(ico)
                return ico

            return flask_icon_process
        # if comp == constants.ITEM_VISUAL_COMPOSITIONS.GEM:
        #     return self._get_gem_icon_process(infobox)
        return self._resize_icon

    def _get_gem_icon_process(self, infobox: dict[str, str]):
        if "gem_style" not in infobox:
            return None
        style = infobox.pop("gem_style")

        def shade(base, style):
            attr_map = {
                "str": "strength",
                "dex": "dexterity",
                "int": "intelligence",
            }
            attrs = {k.lower(): int(infobox.get(f"{v}_percent", 0)) for k, v in attr_map.items()}
            attr = max(attrs, key=attrs.get)
            const = SHADE_LUT[(attr, style)]
            base_rgba = _srgb_to_linear(np.float32(np.asarray(base)) / 255.0)

            # Shade algorithm:
            # * compute luminance influence
            #   float Luminance(float3 color)
            #   {
            #       return dot(float3(0.299, 0.587, 0.114), color);
            #   }
            #   const float luminance_influence = pow(Luminance(original_rgb), 0.02);
            base_rgb = base_rgba[:, :, :3]
            base_a = base_rgba[:, :, 3]
            lum_f = (
                base_rgba[:, :, 0] * 0.2999
                + base_rgba[:, :, 1] * 0.587
                + base_rgba[:, :, 2] * 0.114
            )
            lum_f = np.expand_dims(lum_f, axis=2)
            luminance_influence = lum_f**0.02

            # * convert to HSV
            # Not using the same algorithm, leveraging matplotlib
            hsv = matplotlib.colors.rgb_to_hsv(base_rgb)

            # * shift HSV by XYZ, clamp H
            #   max(modf( hsv_sample.x + effect_params.x, ignore ), 0.024),
            #   saturate( hsv_sample.y + effect_params.y ),
            #   saturate( hsv_sample.z + effect_params.z )
            h2 = np.maximum(np.modf(hsv[:, :, 0] + const.hue_factor)[0], 0.024)
            s2 = np.clip(hsv[:, :, 1] + const.sat_factor, 0.0, 1.0)
            v2 = np.clip(hsv[:, :, 2] + const.val_factor, 0.0, 1.0)

            # * convert to "modified" RGB
            # Not using the same HSV algorithm, leveraging matplotlib
            modified_rgb = matplotlib.colors.hsv_to_rgb(np.stack([h2, s2, v2], axis=2))

            # * mix original RGB and modified RGB by luminance influence weighted by W
            #   const float3 final_rgb = lerp(
            #       modified_rgb,
            #       original_rgb,
            #       lerp(luminance_influence, 0.f, effect_params.w)
            #   );
            def lerp(a, b, f):
                return a * (1.0 - f) + b * f

            final_mix_f = lerp(luminance_influence, 0.0, const.lum_factor)
            final_rgb = lerp(modified_rgb, base_rgb, final_mix_f)

            shifted_rgba = np.dstack((final_rgb, base_a))
            shifted_base = Image.fromarray(np.uint8(_linear_to_srgb(shifted_rgba) * 255.0), "RGBA")

            # * desaturate, but the parameter for that seems to be 1 so won't bother
            #   return Desaturate(float4(final_rgb, 1.f) * original_a, saturation) * input.colour;

            return shifted_base

        def process(img: Image):
            adorn = img.crop((0, 0, 78, 78))
            base = img.crop((2 * 78, 0, 3 * 78, 78))
            if style in (constants.GEM_STYLES.UNUSED_1, constants.GEM_STYLES.UNUSED_2):
                base = shade(base, style)
            ico = Image.alpha_composite(base, adorn)
            ico = self._resize_icon(ico)
            return ico

        return process

    def _print_item_rowid(self, export_row_count, base_item_type):
        # If we're printing less than 100 rows, print every rowid
        if export_row_count <= 100:
            print_granularity = 1
        else:
            print_granularity = 500

        if (self.num_processed == 0) or self.num_processed % print_granularity == 0:
            console(f"Processing item with rowid {base_item_type.rowid}: {base_item_type['Name']}")
        self.num_processed = self.num_processed + 1
        return

    def _shade_sigil(self, tex, color):
        color = np.reshape(np.array(color + (255,)), (1, 1, 4)) / 255.0
        samples = np.asarray(tex, np.float32) / 255.0
        tex_colour = np.dstack((_srgb_to_linear(samples[:, :, :3]), samples[:, :, 3]))
        final = color * tex_colour
        final[:, :, :3] = _linear_to_srgb(final[:, :, :3])
        return Image.fromarray(np.uint8(final * 255.0), "RGBA")
