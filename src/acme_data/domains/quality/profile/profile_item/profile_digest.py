"""Profile digests: the record, its calculation, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_ledger.capped_expectation_score import (
    CappedExpectationScore,
    capped_expectation_score_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileDigestStatus(StrEnum):
    """Where a profile digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ProfileDigest:
    """A profile digest as the profile team keeps it."""

    code: str
    name: str
    schema_version: int
    column: str
    ratio: float
    batch_size: int
    dataset_id: str
    reviewer: str
    revision: int
    status: ProfileDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ProfileDigestStatus) -> bool:
        match self.status:
            case ProfileDigestStatus.PROPOSED:
                return next_ == ProfileDigestStatus.APPROVED or next_ == ProfileDigestStatus.REJECTED
            case ProfileDigestStatus.APPROVED:
                return next_ == ProfileDigestStatus.REJECTED or next_ == ProfileDigestStatus.WITHDRAWN
            case ProfileDigestStatus.REJECTED:
                return next_ == ProfileDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: ProfileDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) * self.ratio, 2)

    def copy(self) -> ProfileDigest:
        return ProfileDigest(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            column=self.column,
            ratio=self.ratio,
            batch_size=self.batch_size,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_profile_digest(code: str, name: str) -> ProfileDigest:
    """Starts a profile digest in status proposed."""
    return ProfileDigest(
        code=code,
        name=name,
        schema_version=0,
        column="",
        ratio=0.0,
        batch_size=0,
        dataset_id="",
        reviewer="",
        revision=0,
        status=ProfileDigestStatus.PROPOSED,
    )


class ProfileDigestModifier(Protocol):
    """One step of the profile digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileDigest, value: float) -> float: ...


@dataclass
class TieredProfileDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapProfileDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedProfileDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumProfileDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ProfileDigestEngine:
    """Runs the profile digest steps in order and keeps a trace of each."""

    steps: list[ProfileDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ProfileDigest) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_profile_digest_engine(flags: Registry) -> ProfileDigestEngine:
    return ProfileDigestEngine(
        steps=[TieredProfileDigestAdjuster(bounds=[2919.0, 3346.0, 5811.0], rates=[1.08, 1.08, 0.82]), CapProfileDigestAdjuster(cap=5628.0), FlaggedProfileDigestAdjuster(flags=flags, flag="profile-digest-batched", percent=-1.5), MinimumProfileDigestAdjuster(minimum=27.2)],
        trace=[],
        floor=3.1,
        ceiling=66665.8,
    )


@dataclass
class ProfileDigestReport:
    """Totals of profile digests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_profile_digest_report(title: str, items: list[ProfileDigest], clock: Clock) -> ProfileDigestReport:
    groups: dict[str, list[ProfileDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ProfileDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ProfileDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_profile_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def profile_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22736.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22736.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_profile_digest(score: float) -> str:
    """Names the band a profile digest score falls in."""
    if score < 4.2:
        return "critical"
    if score < 7.5:
        return "minimal"
    if score < 51.0:
        return "watch"
    if score < 99.5:
        return "low"
    return "high"


def summarize_capped_expectation_scores_for_digest(items: list[CappedExpectationScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_profile_digests_from_score(items: list[CappedExpectationScore]) -> list[ProfileDigest]:
    out: list[ProfileDigest] = []
    for item in items:
        derived = new_profile_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_profile_digest(item: ProfileDigest) -> float:
    return capped_expectation_score_weight(1, True)
