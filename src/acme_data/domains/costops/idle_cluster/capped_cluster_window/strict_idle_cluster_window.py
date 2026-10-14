"""Strict idle cluster windows: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictIdleClusterWindowStatus(StrEnum):
    """Where a strict idle cluster window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictIdleClusterWindow:
    """A strict idle cluster window as the idle cluster team keeps it."""

    code: str
    title: str
    checksum: str
    currency: str
    model_id: str
    amount: float
    status: StrictIdleClusterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictIdleClusterWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictIdleClusterWindowStatus) -> bool:
        match self.status:
            case StrictIdleClusterWindowStatus.CREATED:
                return next_ == StrictIdleClusterWindowStatus.RETIRED
            case StrictIdleClusterWindowStatus.VALIDATED:
                return next_ == StrictIdleClusterWindowStatus.RETIRED
            case StrictIdleClusterWindowStatus.PUBLISHED:
                match next_:
                    case StrictIdleClusterWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictIdleClusterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict idle cluster window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> StrictIdleClusterWindow:
        return StrictIdleClusterWindow(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            currency=self.currency,
            model_id=self.model_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_idle_cluster_window(code: str, title: str) -> StrictIdleClusterWindow:
    """Starts a strict idle cluster window in status created."""
    return StrictIdleClusterWindow(
        code=code,
        title=title,
        checksum="",
        currency="",
        model_id="",
        amount=0.0,
        status=StrictIdleClusterWindowStatus.CREATED,
    )


class StrictIdleClusterWindowRule(Protocol):
    """A rule a strict idle cluster window must pass. Check returns its problems, or none."""

    def check(self, item: StrictIdleClusterWindow) -> list[str]: ...


@dataclass
class StrictIdleClusterWindowAmountRangeRule:
    min: float
    max: float

    def check(self, item: StrictIdleClusterWindow) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictIdleClusterWindowRequiredChecksumRule:
    message: str

    def check(self, item: StrictIdleClusterWindow) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictIdleClusterWindowTitleLengthRule:
    max_length: int

    def check(self, item: StrictIdleClusterWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictIdleClusterWindowCurrencyLengthRule:
    max_length: int

    def check(self, item: StrictIdleClusterWindow) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictIdleClusterWindowAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: StrictIdleClusterWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is unknown"]
        return []


@dataclass
class StrictIdleClusterWindowValidator:
    """Runs every rule of a strict idle cluster window."""

    rules: list[StrictIdleClusterWindowRule]

    def validate(self, item: StrictIdleClusterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictIdleClusterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictIdleClusterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_idle_cluster_window_validator() -> StrictIdleClusterWindowValidator:
    return StrictIdleClusterWindowValidator(
        rules=[StrictIdleClusterWindowAmountRangeRule(min=7.7, max=3457.0), StrictIdleClusterWindowRequiredChecksumRule(message="strict idle cluster window needs a value"), StrictIdleClusterWindowTitleLengthRule(max_length=1000), StrictIdleClusterWindowCurrencyLengthRule(max_length=1000), StrictIdleClusterWindowAllowedCurrencyRule(allowed=[])],
    )


class StrictIdleClusterWindowStore(Protocol):
    """Keeps strict idle cluster windows by code."""

    def find(self, code: str) -> StrictIdleClusterWindow | None: ...

    def save(self, item: StrictIdleClusterWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictIdleClusterWindow]: ...


@dataclass
class MemoryStrictIdleClusterWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictIdleClusterWindow]
    order: list[str]

    def find(self, code: str) -> StrictIdleClusterWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictIdleClusterWindow) -> None:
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

    def list(self) -> list[StrictIdleClusterWindow]:
        out: list[StrictIdleClusterWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_idle_cluster_window_store() -> StrictIdleClusterWindowStore:
    return MemoryStrictIdleClusterWindowStore(items={}, order=[])


@dataclass
class CachedStrictIdleClusterWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictIdleClusterWindowStore
    entries: dict[str, StrictIdleClusterWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictIdleClusterWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictIdleClusterWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictIdleClusterWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictIdleClusterWindow]:
        return self.inner.list()


def new_cached_strict_idle_cluster_window_store(
    inner: MemoryStrictIdleClusterWindowStore,
    ttl: int,
    clock: Clock,
) -> StrictIdleClusterWindowStore:
    return CachedStrictIdleClusterWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictIdleClusterWindowQuery:
    """Selects strict idle cluster windows. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictIdleClusterWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictIdleClusterWindow]) -> list[StrictIdleClusterWindow]:
        matched: list[StrictIdleClusterWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_idle_cluster_windows(
    store: StrictIdleClusterWindowStore,
    query: StrictIdleClusterWindowQuery,
) -> list[StrictIdleClusterWindow]:
    return query.apply(store.list())


class StrictIdleClusterWindowAdjuster(Protocol):
    """One step of the strict idle cluster window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictIdleClusterWindow, value: float) -> float: ...


@dataclass
class PercentStrictIdleClusterWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictIdleClusterWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictIdleClusterWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictIdleClusterWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictIdleClusterWindowAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: StrictIdleClusterWindow, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class TitleStrictIdleClusterWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictIdleClusterWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictIdleClusterWindowEngine:
    """Runs the strict idle cluster window steps in order and keeps a trace of each."""

    steps: list[StrictIdleClusterWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictIdleClusterWindow) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StrictIdleClusterWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_idle_cluster_window_engine(flags: Registry) -> StrictIdleClusterWindowEngine:
    return StrictIdleClusterWindowEngine(
        steps=[PercentStrictIdleClusterWindowAdjuster(percent=-18.1), FlaggedStrictIdleClusterWindowAdjuster(flags=flags, flag="strict-idle-cluster-window-fallback", percent=3.2), StrictIdleClusterWindowAmountOffsetAdjuster(weight=1.49), TitleStrictIdleClusterWindowAdjuster(factors={"south": 1.09})],
        trace=[],
        floor=4.4,
        ceiling=24047.0,
    )


@dataclass
class StrictIdleClusterWindowReport:
    """Totals of strict idle cluster windows by title."""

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


def build_strict_idle_cluster_window_report(
    title: str,
    items: list[StrictIdleClusterWindow],
    clock: Clock,
) -> StrictIdleClusterWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictIdleClusterWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictIdleClusterWindowService:
    """Moves strict idle cluster windows through their life cycle and keeps a journal of what it did."""

    store: StrictIdleClusterWindowStore
    validator: StrictIdleClusterWindowValidator
    clock: Clock
    journal: list[str]
    engine: StrictIdleClusterWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict idle cluster window {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictIdleClusterWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict idle cluster window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictIdleClusterWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict idle cluster window {code} not found")
        result = self.engine.price(item)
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


def new_strict_idle_cluster_window_service(
    store: StrictIdleClusterWindowStore,
    clock: Clock,
    flags: Registry,
) -> StrictIdleClusterWindowService:
    return StrictIdleClusterWindowService(
        store=store,
        validator=default_strict_idle_cluster_window_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_idle_cluster_window_engine(flags),
    )


def strict_idle_cluster_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_idle_cluster_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_strict_idle_cluster_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_strict_idle_cluster_window(score: float) -> str:
    """Names the band a strict idle cluster window score falls in."""
    if score < 89.5:
        return "minimal"
    if score < 90.1:
        return "critical"
    return "elevated"
