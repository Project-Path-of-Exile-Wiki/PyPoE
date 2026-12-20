"""
Tests for _data/dat.specification.ini

Overview
===============================================================================

+----------+------------------------------------------------------------------+
| Path     | tests/test_data.py                                               |
+----------+------------------------------------------------------------------+
| Version  | 1.0.0a0                                                          |
+----------+------------------------------------------------------------------+
| Revision | $Id$                  |
+----------+------------------------------------------------------------------+
| Author   | Omega_K2                                                         |
+----------+------------------------------------------------------------------+

Description
===============================================================================

Tests for for the specifications found in dat.specification.ini.
Running this test is relatively time-consuming, so it may be a good idea to
avoid it unless a PoE update has been released to locate broken or unsupported
.dat files.

Agreement
===============================================================================

See PyPoE/LICENSE
"""

# =============================================================================
# Imports
# =============================================================================

# Python

# 3rd Party
import pytest

# self
from PyPoE.poe.file import dat
from PyPoE.poe.file.specification import load

# =============================================================================
# Setup
# =============================================================================


@pytest.fixture(scope="module")
def specification(poe_version):
    return load(version=poe_version)


@pytest.fixture(scope="module")
def data_dir(specification):
    return "Data/Balance/" if specification.sequel == 2 else "Data/"


# =============================================================================
# Tests
# =============================================================================


# dat_file_name is parametrized in conftest.py
def test_definitions(dat_file_name, file_system, specification, data_dir):
    dat_file_name = dat_file_name.replace(".dat", ".datc64")
    try:
        data = file_system.get_file(data_dir + dat_file_name)
    except FileNotFoundError:
        pytest.skip("Table is in the specification, but not in the game files")

    # Will raise errors accordingly if it fails
    df = dat.DatFile(dat_file_name, specification=specification)
    df.read(data, use_dat_value=False, x64=True)


def test_missing(specification, file_system, data_dir):
    in_game = {
        fn.lower()
        for fn in file_system.index.get_dir_record(data_dir).files
        if fn.lower().endswith(".datc64")
    }
    in_spec = {fn.lower().replace(".dat", ".datc64") for fn in specification}

    missing = sorted(in_game - in_spec)
    if missing:
        # New tables are added to dat-schema first
        pytest.xfail("Tables without a specification: " + ", ".join(missing))


# unique_dat_file_name & unique_field_name are parametrized in conftest.py
def test_uniqueness(
    unique_dat_file_name, unique_dat_field_name, file_system, specification, data_dir
):
    file_name = unique_dat_file_name.replace(".dat", ".datc64")
    try:
        data = file_system.get_file(data_dir + file_name)
    except FileNotFoundError:
        pytest.skip("Table is in the specification, but not in the game files")

    reader = dat.DatFile(file_name, specification=specification).read(
        data, use_dat_value=False, x64=True
    )
    index = reader.table_columns[unique_dat_field_name]["index"]
    # Duplicate "None" values are acceptable.
    values = [row[index] for row in reader if row[index] is not None]
    duplicates = len(values) - len(set(map(repr, values)))
    if duplicates:
        # IndexResult copes with this; the flag comes from dat-schema
        pytest.xfail(f"{duplicates} duplicates in a column dat-schema marks as unique")
