"""Rollback thresholds: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackThresholdStatus(StrEnum):
    """Where a rollback threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollbackThreshold:
    """One rollback threshold, with what the planners need to act on it."""

    code: str
    title: str
    column: str
    summary: str
    external_ref: str
    expires_at: int
    accuracy: float
    attributes: dict[str, str]
    margin: float
    owner_team: str
    active: bool
    status: RollbackThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollbackThresholdStatus) -> bool:
        match self.status:
            case RollbackThresholdStatus.IDLE:
                return next_ == RollbackThresholdStatus.WARMING or next_ == RollbackThresholdStatus.DRAINING
            case RollbackThresholdStatus.WARMING:
                return next_ == RollbackThresholdStatus.READY or next_ == RollbackThresholdStatus.STOPPED
            case RollbackThresholdStatus.READY:
                match next_:
                    case RollbackThresholdStatus.STOPPED:
                        return True
                return False
            case RollbackThresholdStatus.DRAINING:
                return next_ == RollbackThresholdStatus.STOPPED
        return False

    def move_to(self, next_: RollbackThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'rollback threshold'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(self.accuracy * self.margin, 2)

    def copy(self) -> RollbackThreshold:
        return RollbackThreshold(
            code=self.code,
            title=self.title,
            column=self.column,
            summary=self.summary,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            accuracy=self.accuracy,
            attributes=self.attributes,
            margin=self.margin,
            owner_team=self.owner_team,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rollback_threshold(code: str, title: str) -> RollbackThreshold:
    """Starts a rollback threshold in status idle."""
    return RollbackThreshold(
        code=code,
        title=title,
        column="",
        summary="",
        external_ref="",
        expires_at=0,
        accuracy=0.0,
        attributes={},
        margin=0.0,
        owner_team="",
        active=False,
        status=RollbackThresholdStatus.IDLE,
    )


class RollbackThresholdRule(Protocol):
    """A rule a rollback threshold must pass. Check returns its problems, or none."""

    def check(self, item: RollbackThreshold) -> list[str]: ...


@dataclass
class RollbackThresholdCodePrefixRule:
    prefix: str

    def check(self, item: RollbackThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackThresholdColumnLengthRule:
    max_length: int

    def check(self, item: RollbackThreshold) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackThresholdRequiredSummaryRule:
    message: str

    def check(self, item: RollbackThreshold) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackThresholdMarginRangeRule:
    min: float
    max: float

    def check(self, item: RollbackThreshold) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class RollbackThresholdValidator:
    """Runs every rule of a rollback threshold."""

    rules: list[RollbackThresholdRule]

    def validate(self, item: RollbackThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_threshold_validator() -> RollbackThresholdValidator:
    return RollbackThresholdValidator(
        rules=[RollbackThresholdCodePrefixRule(prefix="Q"), RollbackThresholdColumnLengthRule(max_length=3600), RollbackThresholdRequiredSummaryRule(message="rollback threshold needs this field"), RollbackThresholdMarginRangeRule(min=2.2, max=2623.9)],
    )


class RollbackThresholdStore(Protocol):
    """Keeps rollback thresholds by code."""

    def find(self, code: str) -> RollbackThreshold | None: ...

    def save(self, item: RollbackThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackThreshold]: ...


@dataclass
class MemoryRollbackThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackThreshold]
    order: list[str]

    def find(self, code: str) -> RollbackThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackThreshold) -> None:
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

    def list(self) -> list[RollbackThreshold]:
        out: list[RollbackThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_threshold_store() -> RollbackThresholdStore:
    return MemoryRollbackThresholdStore(items={}, order=[])


@dataclass
class CachedRollbackThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackThresholdStore
    entries: dict[str, RollbackThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackThreshold]:
        return self.inner.list()


def new_cached_rollback_threshold_store(
    inner: MemoryRollbackThresholdStore,
    ttl: int,
    clock: Clock,
) -> RollbackThresholdStore:
    return CachedRollbackThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackThresholdQuery:
    """Selects rollback thresholds. Empty fields match all."""

    owner_team: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackThreshold) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackThreshold]) -> list[RollbackThreshold]:
        matched: list[RollbackThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_thresholds(
    store: RollbackThresholdStore,
    query: RollbackThresholdQuery,
) -> list[RollbackThreshold]:
    return query.apply(store.list())


class RollbackThresholdStep(Protocol):
    """One step of the rollback threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackThreshold, value: float) -> float: ...


@dataclass
class RoundingRollbackThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollbackThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollbackThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollbackThresholdMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: RollbackThreshold, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class PercentRollbackThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollbackThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollbackThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackThresholdEngine:
    """Runs the rollback threshold steps in order and keeps a trace of each."""

    steps: list[RollbackThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollbackThreshold) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[RollbackThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rollback_threshold_engine(flags: Registry) -> RollbackThresholdEngine:
    return RollbackThresholdEngine(
        steps=[RoundingRollbackThresholdAdjuster(step=0.1), CapRollbackThresholdAdjuster(cap=10393.0), RollbackThresholdMarginOffsetAdjuster(weight=0.55), PercentRollbackThresholdAdjuster(percent=18.2), MinimumRollbackThresholdAdjuster(minimum=11.3), FlaggedRollbackThresholdAdjuster(flags=flags, flag="rollback-threshold-lenient", percent=8.4)],
        trace=[],
        floor=2.6,
        ceiling=32118.0,
    )


@dataclass
class RollbackThresholdReport:
    """Totals of rollback thresholds by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_rollback_threshold_report(
    title: str,
    items: list[RollbackThreshold],
    clock: Clock,
) -> RollbackThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return RollbackThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackThresholdCoordinator:
    """Moves rollback thresholds through their life cycle and keeps a journal of what it did."""

    store: RollbackThresholdStore
    validator: RollbackThresholdValidator
    clock: Clock
    journal: list[str]
    engine: RollbackThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback threshold {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rollback_threshold_coordinator(
    store: RollbackThresholdStore,
    clock: Clock,
    flags: Registry,
) -> RollbackThresholdCoordinator:
    return RollbackThresholdCoordinator(
        store=store,
        validator=default_rollback_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_threshold_engine(flags),
    )


def normalize_rollback_threshold_code(code: str) -> str:
    """Puts a rollback threshold code in its canonical RT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RT-"):
        return clean
    return f"RT-{clean.replace(' ', '-')}"


def rollback_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_rollback_threshold(score: float) -> str:
    """Names the band a rollback threshold score falls in."""
    if score < 7.1:
        return "medium"
    if score < 26.7:
        return "ok"
    if score < 45.3:
        return "low"
    if score < 70.5:
        return "critical"
    return "minimal"
