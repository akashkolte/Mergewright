"""Shared test setup."""

import datetime

import pytest

# Paths pytest must not collect.
collect_ignore = ["scripts"]


@pytest.fixture
def friday() -> datetime.date:
    return datetime.date(2026, 12, 4)
