"""Replay estimates: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayEstimateStatus(StrEnum):
    """Where a replay estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ReplayEstimate:
    """A replay estimate. Its code is unique within a tenant."""

    code: str
    label: str
    archived: bool
    updated_at: int
    window_days: int
    locale: str
    accuracy: float
    priority: int
    attempts: int
    phone: str
    status: ReplayEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ReplayEstimateStatus) -> bool:
        match self.status:
            case ReplayEstimateStatus.NEW:
                match next_:
                    case ReplayEstimateStatus.RUNNING | ReplayEstimateStatus.DONE:
                        return True
                return False
            case ReplayEstimateStatus.QUEUED:
                match next_:
                    case ReplayEstimateStatus.RUNNING | ReplayEstimateStatus.FAILED:
                        return True
                return False
            case ReplayEstimateStatus.RUNNING:
                return next_ == ReplayEstimateStatus.FAILED
            case ReplayEstimateStatus.DONE:
                match next_:
                    case ReplayEstimateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.priority) * float(self.window_days), 2)

    def copy(self) -> ReplayEstimate:
        return ReplayEstimate(
            code=self.code,
            label=self.label,
            archived=self.archived,
            updated_at=self.updated_at,
            window_days=self.window_days,
            locale=self.locale,
            accuracy=self.accuracy,
            priority=self.priority,
            attempts=self.attempts,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_replay_estimate(code: str, label: str) -> ReplayEstimate:
    """Starts a replay estimate in status new."""
    return ReplayEstimate(
        code=code,
        label=label,
        archived=False,
        updated_at=0,
        window_days=0,
        locale="",
        accuracy=0.0,
        priority=0,
        attempts=0,
        phone="",
        status=ReplayEstimateStatus.NEW,
    )


class ReplayEstimateRule(Protocol):
    """A rule a replay estimate must pass. Check returns its problems, or none."""

    def check(self, item: ReplayEstimate) -> list[str]: ...


@dataclass
class ReplayEstimatePriorityRangeRule:
    min: int
    max: int

    def check(self, item: ReplayEstimate) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ReplayEstimateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ReplayEstimate) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayEstimateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ReplayEstimate) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayEstimateAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ReplayEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ReplayEstimatePhoneLengthRule:
    max_length: int

    def check(self, item: ReplayEstimate) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayEstimateLabelLengthRule:
    max_length: int

    def check(self, item: ReplayEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayEstimateValidator:
    """Runs every rule of a replay estimate."""

    rules: list[ReplayEstimateRule]

    def validate(self, item: ReplayEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_estimate_validator() -> ReplayEstimateValidator:
    return ReplayEstimateValidator(
        rules=[ReplayEstimatePriorityRangeRule(min=64, max=1000), ReplayEstimateAccuracyRangeRule(min=3.7, max=3658.3), ReplayEstimateUpdatedAtRangeRule(min=32, max=3600), ReplayEstimateAllowedLabelRule(allowed=[]), ReplayEstimatePhoneLengthRule(max_length=1000), ReplayEstimateLabelLengthRule(max_length=16)],
    )


class ReplayEstimateStore(Protocol):
    """Keeps replay estimates by code."""

    def find(self, code: str) -> ReplayEstimate | None: ...

    def save(self, item: ReplayEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayEstimate]: ...


@dataclass
class MemoryReplayEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayEstimate]
    order: list[str]

    def find(self, code: str) -> ReplayEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayEstimate) -> None:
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

    def list(self) -> list[ReplayEstimate]:
        out: list[ReplayEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_estimate_store() -> ReplayEstimateStore:
    return MemoryReplayEstimateStore(items={}, order=[])


@dataclass
class CachedReplayEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayEstimateStore
    entries: dict[str, ReplayEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayEstimate]:
        return self.inner.list()


def new_cached_replay_estimate_store(
    inner: MemoryReplayEstimateStore,
    ttl: int,
    clock: Clock,
) -> ReplayEstimateStore:
    return CachedReplayEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayEstimateQuery:
    """Selects replay estimates. Empty fields match all."""

    locale: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayEstimate]) -> list[ReplayEstimate]:
        matched: list[ReplayEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_estimates(store: ReplayEstimateStore, query: ReplayEstimateQuery) -> list[ReplayEstimate]:
    return query.apply(store.list())


class ReplayEstimateFactor(Protocol):
    """One step of the replay estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayEstimate, value: float) -> float: ...


@dataclass
class TieredReplayEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumReplayEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentReplayEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleReplayEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ReplayEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedReplayEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayEstimateEngine:
    """Runs the replay estimate steps in order and keeps a trace of each."""

    steps: list[ReplayEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplayEstimate) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ReplayEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_estimate_engine(flags: Registry) -> ReplayEstimateEngine:
    return ReplayEstimateEngine(
        steps=[TieredReplayEstimateAdjuster(bounds=[5707.0, 6868.0], rates=[1.16, 1.16]), MinimumReplayEstimateAdjuster(minimum=37.0), PercentReplayEstimateAdjuster(percent=-23.4), LocaleReplayEstimateAdjuster(factors={"central": 1.1, "online": 0.99}), FlaggedReplayEstimateAdjuster(flags=flags, flag="replay-estimate-legacy", percent=-2.3)],
        trace=[],
        floor=4.5,
        ceiling=74225.8,
    )


@dataclass
class ReplayEstimateReport:
    """Totals of replay estimates by locale."""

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


def build_replay_estimate_report(title: str, items: list[ReplayEstimate], clock: Clock) -> ReplayEstimateReport:
    groups: dict[str, list[ReplayEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return ReplayEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayEstimateCoordinator:
    """Moves replay estimates through their life cycle and keeps a journal of what it did."""

    store: ReplayEstimateStore
    validator: ReplayEstimateValidator
    clock: Clock
    journal: list[str]
    engine: ReplayEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay estimate {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_replay_estimate_coordinator(
    store: ReplayEstimateStore,
    clock: Clock,
    flags: Registry,
) -> ReplayEstimateCoordinator:
    return ReplayEstimateCoordinator(
        store=store,
        validator=default_replay_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_estimate_engine(flags),
    )


def normalize_replay_estimate_code(code: str) -> str:
    """Puts a replay estimate code in its canonical RE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RE-"):
        return clean
    return f"RE-{clean.replace(' ', '-')}"


def merge_replay_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def replay_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def replay_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
