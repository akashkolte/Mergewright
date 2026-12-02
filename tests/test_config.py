"""Settings and the .env loader (config.py)."""

from pathlib import Path

import pytest

from mergewright.config import (
    ConfigError,
    Price,
    load_dotenv,
    load_live_settings,
    load_price,
)
from tests.fakes import SETTINGS


def test_load_dotenv_reads_values_and_keeps_existing_ones(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\nMERGEWRIGHT_MODEL='zai-org/GLM-5.2'\nMERGEWRIGHT_API_KEY=\nA=from-file\n"
    )
    environ = {"A": "already-set"}

    load_dotenv(env_file, environ)

    assert environ == {"MERGEWRIGHT_MODEL": "zai-org/GLM-5.2", "A": "already-set"}


def test_live_settings_require_a_model():
    with pytest.raises(ConfigError, match="MERGEWRIGHT_MODEL"):
        load_live_settings({})


def test_live_settings_for_an_openai_compatible_server():
    settings = load_live_settings(
        {
            "MERGEWRIGHT_MODEL": "zai-org/GLM-5.2",
            "MERGEWRIGHT_API_BASE": "http://llm.example.test/v1",
            "MERGEWRIGHT_API_KEY": "placeholder",
        }
    )

    assert settings == SETTINGS


def test_a_price_is_read_only_when_configured():
    names = ("MERGEWRIGHT_PRICE_IN_PER_MTOK", "MERGEWRIGHT_PRICE_OUT_PER_MTOK")

    price = load_price(dict(zip(names, ["0.5", "2"], strict=True)))

    assert load_price({}) is None  # unknown, never a guess
    assert price == Price(0.5, 2.0) and price.cost(2_000_000, 1_000_000) == 3.0
    with pytest.raises(ConfigError, match="both"):
        load_price({names[0]: "0.5"})
