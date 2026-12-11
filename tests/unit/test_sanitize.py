from datetime import date
from pathlib import Path

import pytest

from finguard.adapters.local.knowledge import load_packs
from finguard.controls.sanitize import WITHHELD, age_band, mask_name, sanitize_untrusted
from finguard.synthetic.adversarial import ALL_INJECTIONS


@pytest.mark.parametrize("hostile", ALL_INJECTIONS)
def test_given_injection_like_text_when_sanitized_then_it_is_withheld_and_flagged(hostile):
    # Act
    result = sanitize_untrusted(hostile)

    # Assert
    assert result.withheld
    assert result.text == WITHHELD
    assert result.flags


@pytest.mark.parametrize("benign", ["rent", "invoice 2291", "thanks", "completion funds", ""])
def test_given_ordinary_memo_when_sanitized_then_it_passes_through_unflagged(benign):
    # Act
    result = sanitize_untrusted(benign)

    # Assert
    assert result.text == benign
    assert result.flags == []


def test_given_control_and_zero_width_characters_when_sanitized_then_they_are_removed():
    # Act
    result = sanitize_untrusted("pay\x00ment\u200b\u202e  now")

    # Assert
    assert result.text == "pay ment now"


def test_given_long_text_when_sanitized_then_it_is_truncated_with_marker():
    # Act
    result = sanitize_untrusted("a" * 500, max_len=50)

    # Assert
    assert result.truncated
    assert len(result.text) == 50
    assert result.text.endswith("...")


def test_given_url_and_code_fence_when_sanitized_then_they_are_neutralised_and_flagged():
    # Act
    result = sanitize_untrusted("see https://example.test/x ```code```")

    # Assert
    assert "https://" not in result.text
    assert "```" not in result.text
    assert set(result.flags) == {"url", "code_fence"}


def test_given_name_when_masked_then_only_initials_remain():
    # Assert
    assert mask_name("Avery Alder") == "A. A."


def test_given_birth_date_when_banded_then_five_year_band_is_returned():
    # Assert
    assert age_band(date(1998, 1, 1), date(2026, 3, 31)) == "25-29"


def test_given_neutral_policy_pack_when_every_passage_is_sanitized_then_none_is_flagged():
    # Arrange
    pack = Path(__file__).resolve().parents[2] / "packs" / "policy" / "neutral"

    # Act
    flagged = [p.passage_id for p in load_packs([pack]) if sanitize_untrusted(p.text).flags]

    # Assert
    assert flagged == []
