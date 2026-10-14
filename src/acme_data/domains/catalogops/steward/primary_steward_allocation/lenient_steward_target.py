"""Lenient steward targets: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientStewardTargetStatus(StrEnum):
    """Where a lenient steward target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientStewardTarget:
    """A lenient steward target. Its code is unique within a tenant."""

    code: str
    label: str
    expires_at: int
    priority: int
    currency: str
    batch_size: int
    status: LenientStewardTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientStewardTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientStewardTargetStatus) -> bool:
        match self.status:
            case LenientStewardTargetStatus.NEW:
                match next_:
                    case LenientStewardTargetStatus.RUNNING | LenientStewardTargetStatus.FAILED:
                        return True
                return False
            case LenientStewardTargetStatus.QUEUED:
                match next_:
                    case LenientStewardTargetStatus.DONE:
                        return True
                return False
            case LenientStewardTargetStatus.RUNNING:
                return next_ == LenientStewardTargetStatus.FAILED
            case LenientStewardTargetStatus.DONE:
                return next_ == LenientStewardTargetStatus.FAILED
        return False

    def move_to(self, next_: LenientStewardTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient steward target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(float(self.priority) * float(self.batch_size), 2)

    def copy(self) -> LenientStewardTarget:
        return LenientStewardTarget(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            priority=self.priority,
            currency=self.currency,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_steward_target(code: str, label: str) -> LenientStewardTarget:
    """Starts a lenient steward target in status new."""
    return LenientStewardTarget(
        code=code,
        label=label,
        expires_at=0,
        priority=0,
        currency="",
        batch_size=0,
        status=LenientStewardTargetStatus.NEW,
    )


class LenientStewardTargetRule(Protocol):
    """A rule a lenient steward target must pass. Check returns its problems, or none."""

    def check(self, item: LenientStewardTarget) -> list[str]: ...


@dataclass
class LenientStewardTargetExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientStewardTarget) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class LenientStewardTargetLabelLengthRule:
    max_length: int

    def check(self, item: LenientStewardTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientStewardTargetCodeLengthRule:
    max_length: int

    def check(self, item: LenientStewardTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientStewardTargetValidator:
    """Runs every rule of a lenient steward target."""

    rules: list[LenientStewardTargetRule]

    def validate(self, item: LenientStewardTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientStewardTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientStewardTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_steward_target_validator() -> LenientStewardTargetValidator:
    return LenientStewardTargetValidator(
        rules=[LenientStewardTargetExpiresAtRangeRule(min=120, max=86400), LenientStewardTargetLabelLengthRule(max_length=64), LenientStewardTargetCodeLengthRule(max_length=32)],
    )


class LenientStewardTargetStore(Protocol):
    """Keeps lenient steward targets by code."""

    def find(self, code: str) -> LenientStewardTarget | None: ...

    def save(self, item: LenientStewardTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientStewardTarget]: ...


@dataclass
class MemoryLenientStewardTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientStewardTarget]
    order: list[str]

    def find(self, code: str) -> LenientStewardTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientStewardTarget) -> None:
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

    def list(self) -> list[LenientStewardTarget]:
        out: list[LenientStewardTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_steward_target_store() -> LenientStewardTargetStore:
    return MemoryLenientStewardTargetStore(items={}, order=[])


@dataclass
class CachedLenientStewardTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientStewardTargetStore
    entries: dict[str, LenientStewardTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientStewardTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientStewardTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientStewardTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientStewardTarget]:
        return self.inner.list()


def new_cached_lenient_steward_target_store(
    inner: MemoryLenientStewardTargetStore,
    ttl: int,
    clock: Clock,
) -> LenientStewardTargetStore:
    return CachedLenientStewardTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientStewardTargetQuery:
    """Selects lenient steward targets. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientStewardTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientStewardTarget]) -> list[LenientStewardTarget]:
        matched: list[LenientStewardTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_steward_targets(
    store: LenientStewardTargetStore,
    query: LenientStewardTargetQuery,
) -> list[LenientStewardTarget]:
    return query.apply(store.list())


class LenientStewardTargetStep(Protocol):
    """One step of the lenient steward target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientStewardTarget, value: float) -> float: ...


@dataclass
class FlaggedLenientStewardTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientStewardTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientStewardTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientStewardTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientStewardTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientStewardTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientStewardTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientStewardTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientStewardTargetEngine:
    """Runs the lenient steward target steps in order and keeps a trace of each."""

    steps: list[LenientStewardTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientStewardTarget) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientStewardTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_steward_target_engine(flags: Registry) -> LenientStewardTargetEngine:
    return LenientStewardTargetEngine(
        steps=[FlaggedLenientStewardTargetAdjuster(flags=flags, flag="lenient-steward-target-weighted", percent=-7.3), RoundingLenientStewardTargetAdjuster(step=0.05), CapLenientStewardTargetAdjuster(cap=40381.0), MinimumLenientStewardTargetAdjuster(minimum=12.1)],
        trace=[],
        floor=2.5,
        ceiling=99176.6,
    )


@dataclass
class LenientStewardTargetReport:
    """Totals of lenient steward targets by label."""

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


def build_lenient_steward_target_report(
    title: str,
    items: list[LenientStewardTarget],
    clock: Clock,
) -> LenientStewardTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientStewardTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_lenient_steward_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-steward-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_steward_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def lenient_steward_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14585.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14585.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_steward_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
