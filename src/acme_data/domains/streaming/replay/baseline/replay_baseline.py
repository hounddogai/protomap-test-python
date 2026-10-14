"""Replay baselines: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ReplayBaselineStatus(StrEnum):
    """Where a replay baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ReplayBaseline:
    """The record of a replay baseline and its current status."""

    code: str
    name: str
    approved: bool
    revision: int
    locale: str
    source: str
    accuracy: float
    status: ReplayBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ReplayBaselineStatus) -> bool:
        match self.status:
            case ReplayBaselineStatus.PLANNED:
                match next_:
                    case ReplayBaselineStatus.IN_PROGRESS | ReplayBaselineStatus.CANCELLED:
                        return True
                return False
            case ReplayBaselineStatus.SCHEDULED:
                match next_:
                    case ReplayBaselineStatus.COMPLETED:
                        return True
                return False
            case ReplayBaselineStatus.IN_PROGRESS:
                return next_ == ReplayBaselineStatus.COMPLETED
            case ReplayBaselineStatus.COMPLETED:
                match next_:
                    case ReplayBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.revision) + self.accuracy, 2)

    def copy(self) -> ReplayBaseline:
        return ReplayBaseline(
            code=self.code,
            name=self.name,
            approved=self.approved,
            revision=self.revision,
            locale=self.locale,
            source=self.source,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_replay_baseline(code: str, name: str) -> ReplayBaseline:
    """Starts a replay baseline in status planned."""
    return ReplayBaseline(
        code=code,
        name=name,
        approved=False,
        revision=0,
        locale="",
        source="",
        accuracy=0.0,
        status=ReplayBaselineStatus.PLANNED,
    )


class ReplayBaselineRule(Protocol):
    """A rule a replay baseline must pass. Check returns its problems, or none."""

    def check(self, item: ReplayBaseline) -> list[str]: ...


@dataclass
class ReplayBaselineApprovedGuardRule:
    limit: int

    def check(self, item: ReplayBaseline) -> list[str]:
        if item.approved and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while approved"]
        return []


@dataclass
class ReplayBaselineRequiredCodeRule:
    message: str

    def check(self, item: ReplayBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayBaselineAllowedSourceRule:
    allowed: list[str]

    def check(self, item: ReplayBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is not allowed"]
        return []


@dataclass
class ReplayBaselineAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ReplayBaseline) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ReplayBaselineRequiredSourceRule:
    message: str

    def check(self, item: ReplayBaseline) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayBaselineValidator:
    """Runs every rule of a replay baseline."""

    rules: list[ReplayBaselineRule]

    def validate(self, item: ReplayBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_baseline_validator() -> ReplayBaselineValidator:
    return ReplayBaselineValidator(
        rules=[ReplayBaselineApprovedGuardRule(limit=16), ReplayBaselineRequiredCodeRule(message="replay baseline needs an entry"), ReplayBaselineAllowedSourceRule(allowed=[]), ReplayBaselineAccuracyRangeRule(min=9.2, max=2475.8), ReplayBaselineRequiredSourceRule(message="replay baseline needs this field")],
    )


class ReplayBaselineStore(Protocol):
    """Keeps replay baselines by code."""

    def find(self, code: str) -> ReplayBaseline | None: ...

    def save(self, item: ReplayBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayBaseline]: ...


@dataclass
class MemoryReplayBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayBaseline]
    order: list[str]

    def find(self, code: str) -> ReplayBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayBaseline) -> None:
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

    def list(self) -> list[ReplayBaseline]:
        out: list[ReplayBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_baseline_store() -> ReplayBaselineStore:
    return MemoryReplayBaselineStore(items={}, order=[])


@dataclass
class CachedReplayBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayBaselineStore
    entries: dict[str, ReplayBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayBaseline]:
        return self.inner.list()


def new_cached_replay_baseline_store(
    inner: MemoryReplayBaselineStore,
    ttl: int,
    clock: Clock,
) -> ReplayBaselineStore:
    return CachedReplayBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayBaselineQuery:
    """Selects replay baselines. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayBaseline) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayBaseline]) -> list[ReplayBaseline]:
        matched: list[ReplayBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_baselines(store: ReplayBaselineStore, query: ReplayBaselineQuery) -> list[ReplayBaseline]:
    return query.apply(store.list())


class ReplayBaselineModifier(Protocol):
    """One step of the replay baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayBaseline, value: float) -> float: ...


@dataclass
class LocaleReplayBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ReplayBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentReplayBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayBaselineRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ReplayBaseline, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class TieredReplayBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ReplayBaselineEngine:
    """Runs the replay baseline steps in order and keeps a trace of each."""

    steps: list[ReplayBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayBaseline) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_baseline_engine() -> ReplayBaselineEngine:
    return ReplayBaselineEngine(
        steps=[LocaleReplayBaselineAdjuster(factors={"south": 1.16, "west": 1.02, "central": 0.97}), PercentReplayBaselineAdjuster(percent=9.7), ReplayBaselineRevisionOffsetAdjuster(weight=1.01), TieredReplayBaselineAdjuster(bounds=[9526.0, 9637.0], rates=[0.99, 1.07])],
        trace=[],
        floor=0.2,
        ceiling=1348.6,
    )


@dataclass
class ReplayBaselineView:
    """How screens and exports show a replay baseline."""

    code: str
    name_text: str
    approved_text: str
    revision: str
    locale_text: str
    source_text: str
    accuracy_text: str
    status_label: str


def to_replay_baseline_view(item: ReplayBaseline) -> ReplayBaselineView:
    return ReplayBaselineView(
        code=truncate(item.code, 80),
        name_text=item.name,
        approved_text=f"{item.approved}",
        revision=str(item.revision),
        locale_text=item.locale,
        source_text=truncate(item.source, 64),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_replay_baseline_views(items: list[ReplayBaseline]) -> list[ReplayBaselineView]:
    views: list[ReplayBaselineView] = []
    for item in items:
        views.append(to_replay_baseline_view(item))
    return views


def sum_replay_baseline_view(view: ReplayBaselineView) -> float:
    parsed_revision = int(view.revision)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_revision) + parsed_accuracy


@dataclass
class ReplayBaselineManager:
    """Moves replay baselines through their life cycle and keeps a journal of what it did."""

    store: ReplayBaselineStore
    validator: ReplayBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ReplayBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayBaselineStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayBaselineStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay baseline {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_replay_baseline_manager(store: ReplayBaselineStore, clock: Clock) -> ReplayBaselineManager:
    return ReplayBaselineManager(
        store=store,
        validator=default_replay_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_baseline_engine(),
    )


def replay_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_replay_baseline(score: float) -> str:
    """Names the band a replay baseline score falls in."""
    if score < 9.1:
        return "watch"
    if score < 26.8:
        return "low"
    if score < 42.7:
        return "critical"
    return "minimal"


def replay_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def replay_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43063.0:
            break
        spent += amount
        accepted += 1
    return accepted
