"""Scenario configuration for the seeded synthetic data generator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

GENERATOR_VERSION = "1.0.0"


class ScenarioConfig(BaseModel):
    """Size, seed and profile of a synthetic dataset. The same config yields the same data."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seed: int = 20261208
    profile: Literal["standard", "shifted"] = "standard"
    as_of: datetime = datetime(2026, 3, 31, 12, 0, tzinfo=UTC)
    history_days: int = 90
    n_background: int = 360
    n_rings: int = 4
    n_lookalikes: int = 40
    n_noise_alerts: int = 10
    include_adversarial_content: bool = False
    review_threshold: float = 10_000.0


@dataclass(frozen=True)
class ProfileParams:
    """Distribution parameters that differ between the standard and shifted profiles."""

    ring_size: tuple[int, int]
    events_per_mule: tuple[int, int]
    dwell_hours: tuple[float, float]
    pass_ratio: tuple[float, float]
    structuring_share: float
    family_device_share: float
    second_layer_share: float
    alert_rate_mules: float
    alert_rate_lookalikes: float


def profile_params(profile: str) -> ProfileParams:
    if profile == "shifted":
        return ProfileParams(
            ring_size=(4, 6),
            events_per_mule=(2, 6),
            dwell_hours=(2.0, 20.0),
            pass_ratio=(0.75, 0.94),
            structuring_share=0.20,
            family_device_share=0.12,
            second_layer_share=0.35,
            alert_rate_mules=0.65,
            alert_rate_lookalikes=0.70,
        )
    return ProfileParams(
        ring_size=(5, 8),
        events_per_mule=(3, 8),
        dwell_hours=(0.2, 6.0),
        pass_ratio=(0.88, 0.98),
        structuring_share=0.30,
        family_device_share=0.08,
        second_layer_share=0.25,
        alert_rate_mules=0.75,
        alert_rate_lookalikes=0.65,
    )
