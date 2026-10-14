"""Replay checkpoints: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.quota.partition_plan_budget import classify_partition_plan_budget
from acme_data.domains.streaming.partition_plan.quota.partition_plan_quota import PartitionPlanQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ReplayCheckpointStatus(StrEnum):
    """Where a replay checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ReplayCheckpoint:
    """A replay checkpoint as the replay team keeps it."""

    code: str
    label: str
    name: str
    column: str
    source: str
    margin: float
    contact_email: str
    amount: float
    status: ReplayCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ReplayCheckpointStatus) -> bool:
        match self.status:
            case ReplayCheckpointStatus.OPEN:
                match next_:
                    case ReplayCheckpointStatus.RESOLVED:
                        return True
                return False
            case ReplayCheckpointStatus.IN_REVIEW:
                match next_:
                    case ReplayCheckpointStatus.ARCHIVED:
                        return True
                return False
            case ReplayCheckpointStatus.RESOLVED:
                match next_:
                    case ReplayCheckpointStatus.REOPENED | ReplayCheckpointStatus.ARCHIVED:
                        return True
                return False
            case ReplayCheckpointStatus.REOPENED:
                match next_:
                    case ReplayCheckpointStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(self.amount + self.margin, 2)

    def copy(self) -> ReplayCheckpoint:
        return ReplayCheckpoint(
            code=self.code,
            label=self.label,
            name=self.name,
            column=self.column,
            source=self.source,
            margin=self.margin,
            contact_email=self.contact_email,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_replay_checkpoint(code: str, label: str) -> ReplayCheckpoint:
    """Starts a replay checkpoint in status open."""
    return ReplayCheckpoint(
        code=code,
        label=label,
        name="",
        column="",
        source="",
        margin=0.0,
        contact_email="",
        amount=0.0,
        status=ReplayCheckpointStatus.OPEN,
    )


class ReplayCheckpointRule(Protocol):
    """A rule a replay checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ReplayCheckpoint) -> list[str]: ...


@dataclass
class ReplayCheckpointRequiredLabelRule:
    message: str

    def check(self, item: ReplayCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayCheckpointNameLengthRule:
    max_length: int

    def check(self, item: ReplayCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayCheckpointAmountRangeRule:
    min: float
    max: float

    def check(self, item: ReplayCheckpoint) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: ReplayCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class ReplayCheckpointRequiredCodeRule:
    message: str

    def check(self, item: ReplayCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayCheckpointMarginRangeRule:
    min: float
    max: float

    def check(self, item: ReplayCheckpoint) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayCheckpointValidator:
    """Runs every rule of a replay checkpoint."""

    rules: list[ReplayCheckpointRule]

    def validate(self, item: ReplayCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_checkpoint_validator() -> ReplayCheckpointValidator:
    return ReplayCheckpointValidator(
        rules=[ReplayCheckpointRequiredLabelRule(message="replay checkpoint needs a value"), ReplayCheckpointNameLengthRule(max_length=80), ReplayCheckpointAmountRangeRule(min=7.4, max=1841.1), ReplayCheckpointAllowedNameRule(allowed=[]), ReplayCheckpointRequiredCodeRule(message="replay checkpoint needs an entry"), ReplayCheckpointMarginRangeRule(min=7.5, max=4706.6)],
    )


class ReplayCheckpointStore(Protocol):
    """Keeps replay checkpoints by code."""

    def find(self, code: str) -> ReplayCheckpoint | None: ...

    def save(self, item: ReplayCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayCheckpoint]: ...


@dataclass
class MemoryReplayCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayCheckpoint]
    order: list[str]

    def find(self, code: str) -> ReplayCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayCheckpoint) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ReplayCheckpoint]:
        out: list[ReplayCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_checkpoint_store() -> ReplayCheckpointStore:
    return MemoryReplayCheckpointStore(items={}, order=[])


@dataclass
class CachedReplayCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayCheckpointStore
    entries: dict[str, ReplayCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayCheckpoint]:
        return self.inner.list()


def new_cached_replay_checkpoint_store(
    inner: MemoryReplayCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ReplayCheckpointStore:
    return CachedReplayCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayCheckpointQuery:
    """Selects replay checkpoints. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayCheckpoint) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayCheckpoint]) -> list[ReplayCheckpoint]:
        matched: list[ReplayCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_checkpoints(store: ReplayCheckpointStore, query: ReplayCheckpointQuery) -> list[ReplayCheckpoint]:
    return query.apply(store.list())


class ReplayCheckpointFactor(Protocol):
    """One step of the replay checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayCheckpoint, value: float) -> float: ...


@dataclass
class CapReplayCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingReplayCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredReplayCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedReplayCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayCheckpointEngine:
    """Runs the replay checkpoint steps in order and keeps a trace of each."""

    steps: list[ReplayCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayCheckpoint) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_checkpoint_engine(flags: Registry) -> ReplayCheckpointEngine:
    return ReplayCheckpointEngine(
        steps=[CapReplayCheckpointAdjuster(cap=30897.0), RoundingReplayCheckpointAdjuster(step=0.25), TieredReplayCheckpointAdjuster(bounds=[2510.0, 2702.0], rates=[1.05, 0.89]), FlaggedReplayCheckpointAdjuster(flags=flags, flag="replay-checkpoint-rolling", percent=-0.5)],
        trace=[],
        floor=3.8,
        ceiling=4721.5,
    )


@dataclass
class ReplayCheckpointView:
    """How screens and exports show a replay checkpoint."""

    code_text: str
    label: str
    name: str
    column: str
    source: str
    margin: str
    contact_email: str
    amount: str
    status_label: str


def to_replay_checkpoint_view(item: ReplayCheckpoint) -> ReplayCheckpointView:
    return ReplayCheckpointView(
        code_text=truncate(item.code, 64),
        label=truncate(item.label, 64),
        name=item.name,
        column=item.column,
        source=truncate(item.source, 120),
        margin=format(item.margin, ".2f"),
        contact_email=item.contact_email,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_replay_checkpoint_views(items: list[ReplayCheckpoint]) -> list[ReplayCheckpointView]:
    views: list[ReplayCheckpointView] = []
    for item in items:
        views.append(to_replay_checkpoint_view(item))
    return views


def sum_replay_checkpoint_view(view: ReplayCheckpointView) -> float:
    parsed_margin = float(view.margin)
    parsed_amount = float(view.amount)
    return parsed_margin + parsed_amount


def classify_replay_checkpoint(score: float) -> str:
    """Names the band a replay checkpoint score falls in."""
    if score < 9.0:
        return "watch"
    if score < 9.5:
        return "high"
    if score < 66.0:
        return "ok"
    if score < 94.7:
        return "low"
    return "critical"


def replay_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50241.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50241.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_replay_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def replay_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_partition_plan_quotas_for_checkpoint(items: list[PartitionPlanQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_replay_checkpoints_from_quota(items: list[PartitionPlanQuota]) -> list[ReplayCheckpoint]:
    out: list[ReplayCheckpoint] = []
    for item in items:
        derived = new_replay_checkpoint(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_replay_checkpoint(item: ReplayCheckpoint) -> str:
    return classify_partition_plan_budget(item.effective_value())
