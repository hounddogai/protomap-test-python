"""Fallback access request slots: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackAccessRequestSlotStatus(StrEnum):
    """Where a fallback access request slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackAccessRequestSlot:
    """One fallback access request slot, with what the planners need to act on it."""

    code: str
    name: str
    archived: bool
    sample_rate: float
    window_days: int
    unit: str
    status: FallbackAccessRequestSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestSlotStatus) -> bool:
        match self.status:
            case FallbackAccessRequestSlotStatus.REQUESTED:
                match next_:
                    case FallbackAccessRequestSlotStatus.REVOKED:
                        return True
                return False
            case FallbackAccessRequestSlotStatus.GRANTED:
                return next_ == FallbackAccessRequestSlotStatus.REVOKED or next_ == FallbackAccessRequestSlotStatus.EXPIRED
            case FallbackAccessRequestSlotStatus.REVOKED:
                match next_:
                    case FallbackAccessRequestSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackAccessRequestSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback access request slot'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.window_days) * self.sample_rate, 2)

    def copy(self) -> FallbackAccessRequestSlot:
        return FallbackAccessRequestSlot(
            code=self.code,
            name=self.name,
            archived=self.archived,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_access_request_slot(code: str, name: str) -> FallbackAccessRequestSlot:
    """Starts a fallback access request slot in status requested."""
    return FallbackAccessRequestSlot(
        code=code,
        name=name,
        archived=False,
        sample_rate=0.0,
        window_days=0,
        unit="",
        status=FallbackAccessRequestSlotStatus.REQUESTED,
    )


class FallbackAccessRequestSlotRule(Protocol):
    """A rule a fallback access request slot must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAccessRequestSlot) -> list[str]: ...


@dataclass
class FallbackAccessRequestSlotUnitLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestSlot) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestSlotSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAccessRequestSlot) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class FallbackAccessRequestSlotRequiredNameRule:
    message: str

    def check(self, item: FallbackAccessRequestSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAccessRequestSlotAllowedUnitRule:
    allowed: list[str]

    def check(self, item: FallbackAccessRequestSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is blocked"]
        return []


@dataclass
class FallbackAccessRequestSlotValidator:
    """Runs every rule of a fallback access request slot."""

    rules: list[FallbackAccessRequestSlotRule]

    def validate(self, item: FallbackAccessRequestSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAccessRequestSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAccessRequestSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_access_request_slot_validator() -> FallbackAccessRequestSlotValidator:
    return FallbackAccessRequestSlotValidator(
        rules=[FallbackAccessRequestSlotUnitLengthRule(max_length=3600), FallbackAccessRequestSlotSampleRateRangeRule(min=3.8, max=4008.7), FallbackAccessRequestSlotRequiredNameRule(message="fallback access request slot needs this field"), FallbackAccessRequestSlotAllowedUnitRule(allowed=[])],
    )


@dataclass
class FallbackAccessRequestSlotReport:
    """Totals of fallback access request slots by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_fallback_access_request_slot_report(
    title: str,
    items: list[FallbackAccessRequestSlot],
    clock: Clock,
) -> FallbackAccessRequestSlotReport:
    groups: dict[str, list[FallbackAccessRequestSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackAccessRequestSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return FallbackAccessRequestSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_fallback_access_request_slot(score: float) -> str:
    """Names the band a fallback access request slot score falls in."""
    if score < 3.6:
        return "minimal"
    if score < 50.8:
        return "ok"
    return "low"


def probe_fallback_access_request_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-access-request-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
