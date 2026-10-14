"""Certification profiles: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationProfileStatus(StrEnum):
    """Where a certification profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CertificationProfile:
    """A certification profile as the certification team keeps it."""

    code: str
    label: str
    reviewer: str
    model_id: str
    duration_minutes: int
    status: CertificationProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CertificationProfileStatus) -> bool:
        match self.status:
            case CertificationProfileStatus.DRAFT:
                match next_:
                    case CertificationProfileStatus.PENDING | CertificationProfileStatus.ACTIVE:
                        return True
                return False
            case CertificationProfileStatus.PENDING:
                match next_:
                    case CertificationProfileStatus.ACTIVE | CertificationProfileStatus.CLOSED:
                        return True
                return False
            case CertificationProfileStatus.ACTIVE:
                return next_ == CertificationProfileStatus.SUSPENDED
            case CertificationProfileStatus.SUSPENDED:
                match next_:
                    case CertificationProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> CertificationProfile:
        return CertificationProfile(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_certification_profile(code: str, label: str) -> CertificationProfile:
    """Starts a certification profile in status draft."""
    return CertificationProfile(
        code=code,
        label=label,
        reviewer="",
        model_id="",
        duration_minutes=0,
        status=CertificationProfileStatus.DRAFT,
    )


class CertificationProfileStep(Protocol):
    """One step of the certification profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationProfile, value: float) -> float: ...


@dataclass
class RoundingCertificationProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelCertificationProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CertificationProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CertificationProfileDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CertificationProfile, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class TieredCertificationProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCertificationProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationProfileEngine:
    """Runs the certification profile steps in order and keeps a trace of each."""

    steps: list[CertificationProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CertificationProfile) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_certification_profile_engine() -> CertificationProfileEngine:
    return CertificationProfileEngine(
        steps=[RoundingCertificationProfileAdjuster(step=1.0), LabelCertificationProfileAdjuster(factors={"west": 1.06}), CertificationProfileDurationMinutesOffsetAdjuster(weight=0.39), TieredCertificationProfileAdjuster(bounds=[2510.0, 6688.0, 8594.0], rates=[0.85, 1.04, 0.83]), PercentCertificationProfileAdjuster(percent=3.0)],
        trace=[],
        floor=0.4,
        ceiling=30620.5,
    )


@dataclass
class CertificationProfileReport:
    """Totals of certification profiles by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_certification_profile_report(
    title: str,
    items: list[CertificationProfile],
    clock: Clock,
) -> CertificationProfileReport:
    groups: dict[str, list[CertificationProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CertificationProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_certification_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_certification_profile(score: float) -> str:
    """Names the band a certification profile score falls in."""
    if score < 15.2:
        return "elevated"
    if score < 31.7:
        return "medium"
    if score < 59.4:
        return "high"
    if score < 95.8:
        return "watch"
    return "low"


def normalize_certification_profile_code(code: str) -> str:
    """Puts a certification profile code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"
