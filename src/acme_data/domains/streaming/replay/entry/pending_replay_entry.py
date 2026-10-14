"""Pending replay entries: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.assignment.fallback_dead_letter_tier import (
    FallbackDeadLetterTier,
    fallback_dead_letter_tier_weight,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingReplayEntryStatus(StrEnum):
    """Where a pending replay entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingReplayEntry:
    """One pending replay entry, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    tags: list[str]
    category: str
    summary: str
    threshold: float
    priority: int
    cost: float
    channel: str
    status: PendingReplayEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingReplayEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingReplayEntryStatus) -> bool:
        match self.status:
            case PendingReplayEntryStatus.DRAFT:
                return next_ == PendingReplayEntryStatus.CLOSED
            case PendingReplayEntryStatus.PENDING:
                return next_ == PendingReplayEntryStatus.ACTIVE
            case PendingReplayEntryStatus.ACTIVE:
                match next_:
                    case PendingReplayEntryStatus.SUSPENDED:
                        return True
                return False
            case PendingReplayEntryStatus.SUSPENDED:
                return next_ == PendingReplayEntryStatus.CLOSED
        return False

    def move_to(self, next_: PendingReplayEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending replay entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending replay entry'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.priority) - self.cost, 2)

    def copy(self) -> PendingReplayEntry:
        return PendingReplayEntry(
            code=self.code,
            name=self.name,
            region=self.region,
            tags=self.tags,
            category=self.category,
            summary=self.summary,
            threshold=self.threshold,
            priority=self.priority,
            cost=self.cost,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_replay_entry(code: str, name: str) -> PendingReplayEntry:
    """Starts a pending replay entry in status draft."""
    return PendingReplayEntry(
        code=code,
        name=name,
        region="",
        tags=[],
        category="",
        summary="",
        threshold=0.0,
        priority=0,
        cost=0.0,
        channel="",
        status=PendingReplayEntryStatus.DRAFT,
    )


class PendingReplayEntryRule(Protocol):
    """A rule a pending replay entry must pass. Check returns its problems, or none."""

    def check(self, item: PendingReplayEntry) -> list[str]: ...


@dataclass
class PendingReplayEntryTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PendingReplayEntry) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PendingReplayEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingReplayEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class PendingReplayEntryRequiredRegionRule:
    message: str

    def check(self, item: PendingReplayEntry) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayEntryValidator:
    """Runs every rule of a pending replay entry."""

    rules: list[PendingReplayEntryRule]

    def validate(self, item: PendingReplayEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingReplayEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingReplayEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_replay_entry_validator() -> PendingReplayEntryValidator:
    return PendingReplayEntryValidator(
        rules=[PendingReplayEntryTagsLimitRule(max_count=64, banned=["strict", "weighted"]), PendingReplayEntryAllowedCodeRule(allowed=[]), PendingReplayEntryRequiredRegionRule(message="pending replay entry needs this field")],
    )


class PendingReplayEntryAdjuster(Protocol):
    """One step of the pending replay entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingReplayEntry, value: float) -> float: ...


@dataclass
class TieredPendingReplayEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingReplayEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingReplayEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingReplayEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingReplayEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingReplayEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionPendingReplayEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PendingReplayEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingReplayEntryCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PendingReplayEntry, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class MinimumPendingReplayEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingReplayEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingReplayEntryEngine:
    """Runs the pending replay entry steps in order and keeps a trace of each."""

    steps: list[PendingReplayEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingReplayEntry) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingReplayEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_replay_entry_engine(flags: Registry) -> PendingReplayEntryEngine:
    return PendingReplayEntryEngine(
        steps=[TieredPendingReplayEntryAdjuster(bounds=[918.0, 3782.0, 8149.0], rates=[1.06, 1.19, 1.14]), CapPendingReplayEntryAdjuster(cap=46144.0), FlaggedPendingReplayEntryAdjuster(flags=flags, flag="pending-replay-entry-adaptive", percent=-7.2), RegionPendingReplayEntryAdjuster(factors={"central": 0.72, "west": 0.97, "north": 1.12}), PendingReplayEntryCostOffsetAdjuster(weight=1.64), MinimumPendingReplayEntryAdjuster(minimum=30.7)],
        trace=[],
        floor=0.4,
        ceiling=69972.0,
    )


@dataclass
class PendingReplayEntryView:
    """How screens and exports show a pending replay entry."""

    code_text: str
    name: str
    region_text: str
    category_text: str
    summary: str
    threshold: str
    priority: str
    cost: str
    channel: str
    status_label: str


def to_pending_replay_entry_view(item: PendingReplayEntry) -> PendingReplayEntryView:
    return PendingReplayEntryView(
        code_text=item.code,
        name=truncate(item.name, 40),
        region_text=item.region,
        category_text=item.category,
        summary=truncate(item.summary, 120),
        threshold=format(item.threshold, ".2f"),
        priority=str(item.priority),
        cost=format(item.cost, ".2f"),
        channel=truncate(item.channel, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_replay_entry_views(items: list[PendingReplayEntry]) -> list[PendingReplayEntryView]:
    views: list[PendingReplayEntryView] = []
    for item in items:
        views.append(to_pending_replay_entry_view(item))
    return views


def sum_pending_replay_entry_view(view: PendingReplayEntryView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_priority = int(view.priority)
    parsed_cost = float(view.cost)
    return parsed_threshold + float(parsed_priority) + parsed_cost


def pending_replay_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def pending_replay_entry_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_pending_replay_entry_code(code: str) -> str:
    """Puts a pending replay entry code in its canonical PRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRE-"):
        return clean
    return f"PRE-{clean.replace(' ', '-')}"


def probe_pending_replay_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-replay-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_dead_letter_tiers_for_entry(items: list[FallbackDeadLetterTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_pending_replay_entries_from_tier(items: list[FallbackDeadLetterTier]) -> list[PendingReplayEntry]:
    out: list[PendingReplayEntry] = []
    for item in items:
        derived = new_pending_replay_entry(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_pending_replay_entry(item: PendingReplayEntry) -> float:
    return fallback_dead_letter_tier_weight(7, True)
