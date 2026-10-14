"""Global throttle preferences: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_quota.seasonal_backfill_quota import (
    SeasonalBackfillQuota,
    seasonal_backfill_quota_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalThrottlePreferenceStatus(StrEnum):
    """Where a global throttle preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalThrottlePreference:
    """A global throttle preference as the throttle team keeps it."""

    code: str
    name: str
    created_at: int
    archived: bool
    locale: str
    job_id: str
    capacity: int
    reviewer: str
    status: GlobalThrottlePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalThrottlePreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalThrottlePreferenceStatus) -> bool:
        match self.status:
            case GlobalThrottlePreferenceStatus.IDLE:
                match next_:
                    case GlobalThrottlePreferenceStatus.READY:
                        return True
                return False
            case GlobalThrottlePreferenceStatus.WARMING:
                match next_:
                    case GlobalThrottlePreferenceStatus.READY:
                        return True
                return False
            case GlobalThrottlePreferenceStatus.READY:
                return next_ == GlobalThrottlePreferenceStatus.STOPPED
            case GlobalThrottlePreferenceStatus.DRAINING:
                return next_ == GlobalThrottlePreferenceStatus.STOPPED
        return False

    def move_to(self, next_: GlobalThrottlePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global throttle preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_volume(self) -> float:
        return round(float(self.created_at) + float(self.capacity), 2)

    def copy(self) -> GlobalThrottlePreference:
        return GlobalThrottlePreference(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            archived=self.archived,
            locale=self.locale,
            job_id=self.job_id,
            capacity=self.capacity,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_throttle_preference(code: str, name: str) -> GlobalThrottlePreference:
    """Starts a global throttle preference in status idle."""
    return GlobalThrottlePreference(
        code=code,
        name=name,
        created_at=0,
        archived=False,
        locale="",
        job_id="",
        capacity=0,
        reviewer="",
        status=GlobalThrottlePreferenceStatus.IDLE,
    )


class GlobalThrottlePreferenceAdjuster(Protocol):
    """One step of the global throttle preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalThrottlePreference, value: float) -> float: ...


@dataclass
class CapGlobalThrottlePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalThrottlePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalThrottlePreferenceCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: GlobalThrottlePreference, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingGlobalThrottlePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalThrottlePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalThrottlePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalThrottlePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleGlobalThrottlePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: GlobalThrottlePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalThrottlePreferenceEngine:
    """Runs the global throttle preference steps in order and keeps a trace of each."""

    steps: list[GlobalThrottlePreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalThrottlePreference) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalThrottlePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_throttle_preference_engine() -> GlobalThrottlePreferenceEngine:
    return GlobalThrottlePreferenceEngine(
        steps=[CapGlobalThrottlePreferenceAdjuster(cap=40385.0), GlobalThrottlePreferenceCreatedAtOffsetAdjuster(weight=1.81), RoundingGlobalThrottlePreferenceAdjuster(step=0.1), MinimumGlobalThrottlePreferenceAdjuster(minimum=41.9), LocaleGlobalThrottlePreferenceAdjuster(factors={"east": 1.3, "south": 0.75})],
        trace=[],
        floor=3.1,
        ceiling=93648.3,
    )


@dataclass
class GlobalThrottlePreferenceReport:
    """Totals of global throttle preferences by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_global_throttle_preference_report(
    title: str,
    items: list[GlobalThrottlePreference],
    clock: Clock,
) -> GlobalThrottlePreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalThrottlePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_throttle_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-throttle-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def global_throttle_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_global_throttle_preference_code(code: str) -> str:
    """Puts a global throttle preference code in its canonical GTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTP-"):
        return clean
    return f"GTP-{clean.replace(' ', '-')}"


def summarize_seasonal_backfill_quotas_for_preference(items: list[SeasonalBackfillQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_global_throttle_preferences_from_quota(
    items: list[SeasonalBackfillQuota],
) -> list[GlobalThrottlePreference]:
    out: list[GlobalThrottlePreference] = []
    for item in items:
        derived = new_global_throttle_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_global_throttle_preference(item: GlobalThrottlePreference) -> float:
    return seasonal_backfill_quota_weight(3, True)
