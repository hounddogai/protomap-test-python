"""Shadow tiers: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowTierStatus(StrEnum):
    """Where a shadow tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ShadowTier:
    """A shadow tier as the shadow team keeps it."""

    code: str
    label: str
    notes: str
    minimum: float
    ends_at: int
    ratio: float
    owner_id: str
    quantity: int
    ceiling: float
    source: str
    name: str
    status: ShadowTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ShadowTierStatus) -> bool:
        match self.status:
            case ShadowTierStatus.DRAFT:
                return next_ == ShadowTierStatus.ACTIVE
            case ShadowTierStatus.PENDING:
                match next_:
                    case ShadowTierStatus.SUSPENDED | ShadowTierStatus.CLOSED:
                        return True
                return False
            case ShadowTierStatus.ACTIVE:
                return next_ == ShadowTierStatus.CLOSED
            case ShadowTierStatus.SUSPENDED:
                match next_:
                    case ShadowTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.minimum + float(self.ends_at), 2)

    def copy(self) -> ShadowTier:
        return ShadowTier(
            code=self.code,
            label=self.label,
            notes=self.notes,
            minimum=self.minimum,
            ends_at=self.ends_at,
            ratio=self.ratio,
            owner_id=self.owner_id,
            quantity=self.quantity,
            ceiling=self.ceiling,
            source=self.source,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_shadow_tier(code: str, label: str) -> ShadowTier:
    """Starts a shadow tier in status draft."""
    return ShadowTier(
        code=code,
        label=label,
        notes="",
        minimum=0.0,
        ends_at=0,
        ratio=0.0,
        owner_id="",
        quantity=0,
        ceiling=0.0,
        source="",
        name="",
        status=ShadowTierStatus.DRAFT,
    )


class ShadowTierRule(Protocol):
    """A rule a shadow tier must pass. Check returns its problems, or none."""

    def check(self, item: ShadowTier) -> list[str]: ...


@dataclass
class ShadowTierOwnerIdLengthRule:
    max_length: int

    def check(self, item: ShadowTier) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowTierCodeLengthRule:
    max_length: int

    def check(self, item: ShadowTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowTierAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ShadowTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is missing"]
        return []


@dataclass
class ShadowTierLabelLengthRule:
    max_length: int

    def check(self, item: ShadowTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowTierQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ShadowTier) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ShadowTierEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ShadowTier) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowTierValidator:
    """Runs every rule of a shadow tier."""

    rules: list[ShadowTierRule]

    def validate(self, item: ShadowTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_tier_validator() -> ShadowTierValidator:
    return ShadowTierValidator(
        rules=[ShadowTierOwnerIdLengthRule(max_length=16), ShadowTierCodeLengthRule(max_length=120), ShadowTierAllowedNotesRule(allowed=["pending", "scheduled", "weighted"]), ShadowTierLabelLengthRule(max_length=80), ShadowTierQuantityRangeRule(min=1000, max=86400), ShadowTierEndsAtRangeRule(min=1000, max=1000)],
    )


@dataclass
class ShadowTierReport:
    """Totals of shadow tiers by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_shadow_tier_report(title: str, items: list[ShadowTier], clock: Clock) -> ShadowTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ShadowTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def shadow_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_shadow_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def shadow_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
