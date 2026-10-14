"""Arithmetic helpers: clamping, rounding, and simple statistics."""

from __future__ import annotations

import math


def clamp(value: int, low: int, high: int) -> int:
    if value < low:
        return low
    if value > high:
        return high
    return value


def clamp_float(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def percent(part: float, whole: float) -> float:
    """Returns part as a percentage of whole, rounded to two places, and 0 when whole is 0."""
    if whole == 0.0:
        return 0.0
    return round(part / whole * 100.0, 2)


def round_to(value: float, step: float) -> float:
    if step <= 0.0:
        return value
    return float(math.floor(value / step + 0.5)) * step


def mean(values: list[float]) -> float:
    if len(values) == 0:
        return 0.0
    total = 0.0
    for value in values:
        total += value
    return total / float(len(values))


def sorted_floats(values: list[float]) -> list[float]:
    """Returns the values in ascending order, leaving the input as it was."""
    sorted_ = list(values)
    for i in range(len(sorted_)):
        for k in range(len(sorted_) - i - 1):
            if sorted_[k] > sorted_[k + 1]:
                swap = sorted_[k]
                sorted_[k] = sorted_[k + 1]
                sorted_[k + 1] = swap
    return sorted_


def percentile(values: list[float], p: float) -> float:
    """Returns the p-th percentile by the nearest-rank method."""
    if len(values) == 0:
        return 0.0
    sorted_ = sorted_floats(values)
    rank = int(p / 100.0 * float(len(sorted_) - 1))
    return sorted_[clamp(rank, 0, len(sorted_) - 1)]


def weighted_mean(values: list[float], weights: list[float]) -> float:
    if len(values) != len(weights):
        raise ValueError(f"got {len(values)} values but {len(weights)} weights")
    sum_ = 0.0
    weight = 0.0
    for i in range(len(values)):
        sum_ += values[i] * weights[i]
        weight += weights[i]
    if weight == 0.0:
        return 0.0
    return sum_ / weight


def growth_rate(previous: float, current: float) -> float:
    if previous == 0.0:
        return 0.0
    return round((current - previous) / abs(previous), 2)
