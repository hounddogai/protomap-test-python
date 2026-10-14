"""Replay policies: the record, its validation rules, stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.quota.global_schema_quota import global_schema_quota_bucket
from acme_data.domains.streaming.schema.quota.schema_cycle import SchemaCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayPolicyStatus(StrEnum):
    """Where a replay policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ReplayPolicy:
    """A replay policy. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    expires_at: int
    category: str
    updated_at: int
    floor_value: float
    dataset_id: str
    ends_at: int
    status: ReplayPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ReplayPolicyStatus) -> bool:
        match self.status:
            case ReplayPolicyStatus.DRAFT:
                match next_:
                    case ReplayPolicyStatus.PENDING:
                        return True
                return False
            case ReplayPolicyStatus.PENDING:
                match next_:
                    case ReplayPolicyStatus.SUSPENDED | ReplayPolicyStatus.CLOSED:
                        return True
                return False
            case ReplayPolicyStatus.ACTIVE:
                match next_:
                    case ReplayPolicyStatus.SUSPENDED | ReplayPolicyStatus.CLOSED:
                        return True
                return False
            case ReplayPolicyStatus.SUSPENDED:
                return next_ == ReplayPolicyStatus.CLOSED
        return False

    def move_to(self, next_: ReplayPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.expires_at) - self.floor_value, 2)

    def copy(self) -> ReplayPolicy:
        return ReplayPolicy(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            expires_at=self.expires_at,
            category=self.category,
            updated_at=self.updated_at,
            floor_value=self.floor_value,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_replay_policy(code: str, name: str) -> ReplayPolicy:
    """Starts a replay policy in status draft."""
    return ReplayPolicy(
        code=code,
        name=name,
        grace_days=0,
        expires_at=0,
        category="",
        updated_at=0,
        floor_value=0.0,
        dataset_id="",
        ends_at=0,
        status=ReplayPolicyStatus.DRAFT,
    )


class ReplayPolicyRule(Protocol):
    """A rule a replay policy must pass. Check returns its problems, or none."""

    def check(self, item: ReplayPolicy) -> list[str]: ...


@dataclass
class ReplayPolicyRequiredDatasetIdRule:
    message: str

    def check(self, item: ReplayPolicy) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayPolicyDatasetIdLengthRule:
    max_length: int

    def check(self, item: ReplayPolicy) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayPolicyGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ReplayPolicy) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ReplayPolicyRequiredNameRule:
    message: str

    def check(self, item: ReplayPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayPolicyValidator:
    """Runs every rule of a replay policy."""

    rules: list[ReplayPolicyRule]

    def validate(self, item: ReplayPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_policy_validator() -> ReplayPolicyValidator:
    return ReplayPolicyValidator(
        rules=[ReplayPolicyRequiredDatasetIdRule(message="replay policy needs this field"), ReplayPolicyDatasetIdLengthRule(max_length=16), ReplayPolicyGraceDaysRangeRule(min=120, max=3600), ReplayPolicyRequiredNameRule(message="replay policy needs a value")],
    )


class ReplayPolicyStore(Protocol):
    """Keeps replay policies by code."""

    def find(self, code: str) -> ReplayPolicy | None: ...

    def save(self, item: ReplayPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayPolicy]: ...


@dataclass
class MemoryReplayPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayPolicy]
    order: list[str]

    def find(self, code: str) -> ReplayPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayPolicy) -> None:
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

    def list(self) -> list[ReplayPolicy]:
        out: list[ReplayPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_policy_store() -> ReplayPolicyStore:
    return MemoryReplayPolicyStore(items={}, order=[])


@dataclass
class CachedReplayPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayPolicyStore
    entries: dict[str, ReplayPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayPolicy]:
        return self.inner.list()


def new_cached_replay_policy_store(inner: MemoryReplayPolicyStore, ttl: int, clock: Clock) -> ReplayPolicyStore:
    return CachedReplayPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayPolicyQuery:
    """Selects replay policies. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayPolicy]) -> list[ReplayPolicy]:
        matched: list[ReplayPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_policies(store: ReplayPolicyStore, query: ReplayPolicyQuery) -> list[ReplayPolicy]:
    return query.apply(store.list())


class ReplayPolicyFactor(Protocol):
    """One step of the replay policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayPolicy, value: float) -> float: ...


@dataclass
class CapReplayPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredReplayPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingReplayPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedReplayPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayPolicyFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ReplayPolicy, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class ReplayPolicyEngine:
    """Runs the replay policy steps in order and keeps a trace of each."""

    steps: list[ReplayPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplayPolicy) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ReplayPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_policy_engine(flags: Registry) -> ReplayPolicyEngine:
    return ReplayPolicyEngine(
        steps=[CapReplayPolicyAdjuster(cap=6097.0), TieredReplayPolicyAdjuster(bounds=[1501.0, 3866.0, 7078.0], rates=[0.96, 0.83, 0.81]), RoundingReplayPolicyAdjuster(step=0.25), FlaggedReplayPolicyAdjuster(flags=flags, flag="replay-policy-default", percent=-5.2), ReplayPolicyFloorValueOffsetAdjuster(weight=0.45)],
        trace=[],
        floor=0.4,
        ceiling=44779.1,
    )


@dataclass
class ReplayPolicyReport:
    """Totals of replay policies by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_replay_policy_report(title: str, items: list[ReplayPolicy], clock: Clock) -> ReplayPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ReplayPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_replay_policy_code(code: str) -> str:
    """Puts a replay policy code in its canonical RP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RP-"):
        return clean
    return f"RP-{clean.replace(' ', '-')}"


def merge_replay_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def replay_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_schema_cycles_for_policy(items: list[SchemaCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_replay_policies_from_cycle(items: list[SchemaCycle]) -> list[ReplayPolicy]:
    out: list[ReplayPolicy] = []
    for item in items:
        derived = new_replay_policy(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_replay_policy(item: ReplayPolicy) -> str:
    return global_schema_quota_bucket(item.net_exposure())
