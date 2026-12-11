from __future__ import annotations

import pytest

from finguard.domain.canonical import canonical_json, stable_numbers


def test_given_integral_floats_when_made_stable_then_they_hash_like_the_ints():
    # Arrange
    with_floats = {"a": 1.0, "b": [2.0, {"c": -3.0}], "d": 0.0}
    with_ints = {"a": 1, "b": [2, {"c": -3}], "d": 0}

    # Act & Assert
    assert canonical_json(stable_numbers(with_floats)) == canonical_json(with_ints)


@pytest.mark.parametrize("value", [0.5, 2.0**60, True, False, None, "1.0", [1.5]])
def test_given_other_values_when_made_stable_then_they_are_unchanged(value):
    # Act & Assert
    assert stable_numbers(value) == value
    assert type(stable_numbers(value)) is type(value)
