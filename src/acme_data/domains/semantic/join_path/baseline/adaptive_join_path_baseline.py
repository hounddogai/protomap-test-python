"""Adaptive join path baselines: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveJoinPathBaselineStatus(StrEnum):
    """Where a adaptive join path baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveJoinPathBaseline:
    """The record of a adaptive join path baseline and its current status."""

    code: str
    title: str
    pinned: bool
    sequence: int
    minimum: float
    status: AdaptiveJoinPathBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveJoinPathBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveJoinPathBaselineStatus) -> bool:
        match self.status:
            case AdaptiveJoinPathBaselineStatus.DRAFT:
                match next_:
                    case AdaptiveJoinPathBaselineStatus.SUSPENDED | AdaptiveJoinPathBaselineStatus.CLOSED:
                        return True
                return False
            case AdaptiveJoinPathBaselineStatus.PENDING:
                return next_ == AdaptiveJoinPathBaselineStatus.SUSPENDED or next_ == AdaptiveJoinPathBaselineStatus.CLOSED
            case AdaptiveJoinPathBaselineStatus.ACTIVE:
                match next_:
                    case AdaptiveJoinPathBaselineStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveJoinPathBaselineStatus.SUSPENDED:
                return next_ == AdaptiveJoinPathBaselineStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveJoinPathBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive join path baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive join path baseline'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.sequence) * self.minimum, 2)

    def copy(self) -> AdaptiveJoinPathBaseline:
        return AdaptiveJoinPathBaseline(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            sequence=self.sequence,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_join_path_baseline(code: str, title: str) -> AdaptiveJoinPathBaseline:
    """Starts a adaptive join path baseline in status draft."""
    return AdaptiveJoinPathBaseline(
        code=code,
        title=title,
        pinned=False,
        sequence=0,
        minimum=0.0,
        status=AdaptiveJoinPathBaselineStatus.DRAFT,
    )


class AdaptiveJoinPathBaselineRule(Protocol):
    """A rule a adaptive join path baseline must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveJoinPathBaseline) -> list[str]: ...


@dataclass
class AdaptiveJoinPathBaselineRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveJoinPathBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveJoinPathBaselineCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveJoinPathBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveJoinPathBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AdaptiveJoinPathBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class AdaptiveJoinPathBaselineCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveJoinPathBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveJoinPathBaselineValidator:
    """Runs every rule of a adaptive join path baseline."""

    rules: list[AdaptiveJoinPathBaselineRule]

    def validate(self, item: AdaptiveJoinPathBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveJoinPathBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveJoinPathBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_join_path_baseline_validator() -> AdaptiveJoinPathBaselineValidator:
    return AdaptiveJoinPathBaselineValidator(
        rules=[AdaptiveJoinPathBaselineRequiredTitleRule(message="adaptive join path baseline needs this field"), AdaptiveJoinPathBaselineCodeLengthRule(max_length=80), AdaptiveJoinPathBaselineAllowedTitleRule(allowed=["primary", "pending", "scheduled"]), AdaptiveJoinPathBaselineCodePrefixRule(prefix="OPS")],
    )


class AdaptiveJoinPathBaselineStore(Protocol):
    """Keeps adaptive join path baselines by code."""

    def find(self, code: str) -> AdaptiveJoinPathBaseline | None: ...

    def save(self, item: AdaptiveJoinPathBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveJoinPathBaseline]: ...


@dataclass
class MemoryAdaptiveJoinPathBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveJoinPathBaseline]
    order: list[str]

    def find(self, code: str) -> AdaptiveJoinPathBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveJoinPathBaseline) -> None:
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

    def list(self) -> list[AdaptiveJoinPathBaseline]:
        out: list[AdaptiveJoinPathBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_join_path_baseline_store() -> AdaptiveJoinPathBaselineStore:
    return MemoryAdaptiveJoinPathBaselineStore(items={}, order=[])


@dataclass
class CachedAdaptiveJoinPathBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveJoinPathBaselineStore
    entries: dict[str, AdaptiveJoinPathBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveJoinPathBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveJoinPathBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveJoinPathBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveJoinPathBaseline]:
        return self.inner.list()


def new_cached_adaptive_join_path_baseline_store(
    inner: MemoryAdaptiveJoinPathBaselineStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveJoinPathBaselineStore:
    return CachedAdaptiveJoinPathBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveJoinPathBaselineQuery:
    """Selects adaptive join path baselines. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveJoinPathBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveJoinPathBaseline]) -> list[AdaptiveJoinPathBaseline]:
        matched: list[AdaptiveJoinPathBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_join_path_baselines(
    store: AdaptiveJoinPathBaselineStore,
    query: AdaptiveJoinPathBaselineQuery,
) -> list[AdaptiveJoinPathBaseline]:
    return query.apply(store.list())


class AdaptiveJoinPathBaselineAdjuster(Protocol):
    """One step of the adaptive join path baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveJoinPathBaseline, value: float) -> float: ...


@dataclass
class MinimumAdaptiveJoinPathBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveJoinPathBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveJoinPathBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveJoinPathBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveJoinPathBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveJoinPathBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveJoinPathBaselineSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: AdaptiveJoinPathBaseline, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class TitleAdaptiveJoinPathBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveJoinPathBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveJoinPathBaselineEngine:
    """Runs the adaptive join path baseline steps in order and keeps a trace of each."""

    steps: list[AdaptiveJoinPathBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveJoinPathBaseline) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveJoinPathBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_join_path_baseline_engine(flags: Registry) -> AdaptiveJoinPathBaselineEngine:
    return AdaptiveJoinPathBaselineEngine(
        steps=[MinimumAdaptiveJoinPathBaselineAdjuster(minimum=8.7), RoundingAdaptiveJoinPathBaselineAdjuster(step=0.1), FlaggedAdaptiveJoinPathBaselineAdjuster(flags=flags, flag="adaptive-join-path-baseline-seasonal", percent=6.4), AdaptiveJoinPathBaselineSequenceOffsetAdjuster(weight=0.42), TitleAdaptiveJoinPathBaselineAdjuster(factors={"south": 0.87, "central": 1.27, "retail": 0.82})],
        trace=[],
        floor=0.6,
        ceiling=43167.2,
    )


@dataclass
class AdaptiveJoinPathBaselineReport:
    """Totals of adaptive join path baselines by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_adaptive_join_path_baseline_report(
    title: str,
    items: list[AdaptiveJoinPathBaseline],
    clock: Clock,
) -> AdaptiveJoinPathBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveJoinPathBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveJoinPathBaselineManager:
    """Moves adaptive join path baselines through their life cycle and keeps a journal of what it did."""

    store: AdaptiveJoinPathBaselineStore
    validator: AdaptiveJoinPathBaselineValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveJoinPathBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveJoinPathBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveJoinPathBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path baseline {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_adaptive_join_path_baseline_manager(
    store: AdaptiveJoinPathBaselineStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveJoinPathBaselineManager:
    return AdaptiveJoinPathBaselineManager(
        store=store,
        validator=default_adaptive_join_path_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_join_path_baseline_engine(flags),
    )


def adaptive_join_path_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38691.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38691.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_join_path_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_adaptive_join_path_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_join_path_baseline(score: float) -> str:
    """Names the band a adaptive join path baseline score falls in."""
    if score < 26.8:
        return "minimal"
    if score < 57.9:
        return "low"
    return "medium"
