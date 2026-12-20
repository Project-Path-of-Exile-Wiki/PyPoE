"""


Overview
===============================================================================

+----------+------------------------------------------------------------------+
| Path     | tests/conftest.py                                                |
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
"""

# =============================================================================
# Imports
# =============================================================================

# 3rd-party
import pytest

from PyPoE.cli.exporter import config
from PyPoE.cli.exporter.core import setup_config

# self
from PyPoE.poe.constants import DISTRIBUTOR, VERSION
from PyPoE.poe.file import dat
from PyPoE.poe.file.file_system import FileSystem
from PyPoE.poe.file.specification import load
from PyPoE.poe.path import PoEPath

# =============================================================================
# Globals
# =============================================================================

__all__ = []
_argparse_versions = {
    "stable": VERSION.STABLE,
    "beta": VERSION.BETA,
    "alpha": VERSION.ALPHA,
    "generated": VERSION.GENERATED,
    "poe2": VERSION.POE2,
}

# =============================================================================
# Classes
# =============================================================================

# =============================================================================
# Functions
# =============================================================================


def get_version(config):
    return _argparse_versions[config.getoption("--poe-version")]


# =============================================================================
# pytest generators
# =============================================================================


def pytest_addoption(parser):
    parser.addoption(
        "--poe-version",
        action="store",
        choices=list(_argparse_versions.keys()),
        default="generated",
        help=(
            "Target version of path of exile; different version will test "
            "against different specifications."
        ),
    )
    parser.addoption(
        "--poe-path",
        action="store",
        default=None,
        help=(
            "Game folder to test against; by default the installed client for "
            "the selected version is used."
        ),
    )


def pytest_generate_tests(metafunc):
    if "dat_file_name" in metafunc.fixturenames:
        file_names = [fn for fn in load(version=get_version(metafunc.config))]

        metafunc.parametrize("dat_file_name", file_names)
    elif (
        "unique_dat_file_name" in metafunc.fixturenames
        and "unique_dat_field_name" in metafunc.fixturenames
    ):
        tests = []
        for file_name, file_section in load(version=get_version(metafunc.config)).items():
            for field_name, field_section in file_section["fields"].items():
                if not field_section["unique"]:
                    continue
                tests.append((file_name, field_name))

        metafunc.parametrize(
            ("unique_dat_file_name", "unique_dat_field_name"),
            tests,
        )


# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture(scope="session")
def poe_version(request) -> VERSION:
    v = get_version(request.config)
    return v


@pytest.fixture(scope="session")
def poe_path(request, poe_version: VERSION) -> str:
    path = request.config.getoption("--poe-path")
    if path:
        return path

    paths = PoEPath(
        version=poe_version, distributor=DISTRIBUTOR.INTERNATIONAL
    ).get_installation_paths(only_existing=True)

    if paths:
        return paths[0]
    else:
        pytest.skip("Path of Exile installation not found.")


@pytest.fixture(scope="session")
def file_system(poe_path) -> FileSystem:
    return FileSystem(poe_path)


@pytest.fixture(scope="session")
def rr(file_system: FileSystem, poe_version: VERSION) -> dat.RelationalReader:
    return dat.RelationalReader(
        path_or_file_system=file_system,
        specification=load(version=poe_version),
        read_options={
            # When we use this, speed > dat value features
            "use_dat_value": False,
            "x64": True,
        },
        raise_error_on_missing_relation=False,
    )


@pytest.fixture(scope="session")
def poe1_only(poe_version: VERSION):
    if poe_version == VERSION.POE2:
        pytest.skip("Tests Path of Exile 1 content")


@pytest.fixture(scope="session")
def cli_config():
    setup_config()
    config.set_option("language", "English")


@pytest.fixture(scope="session")
def poe1_cli_config(cli_config):
    if config.get_option("version") == VERSION.POE2:
        pytest.skip("pypoe_exporter is set up for Path of Exile 2")
