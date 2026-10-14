"""Feature view summaries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewSummaryStatus(StrEnum):
    """Where a feature view summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewSummary:
    """The record of a feature view summary and its current status."""

    code: str
    name: str
    checksum: str
    budget: float
    partition: str
    maximum: float
    channel: str
    phone: str
    duration_minutes: int
    title: str
    status: FeatureViewSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewSummaryStatus) -> bool:
        match self.status:
            case FeatureViewSummaryStatus.REQUESTED:
                match next_:
                    case FeatureViewSummaryStatus.REVOKED:
                        return True
                return False
            case FeatureViewSummaryStatus.GRANTED:
                return next_ == FeatureViewSummaryStatus.REVOKED
            case FeatureViewSummaryStatus.REVOKED:
                match next_:
                    case FeatureViewSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) - self.budget, 2)

    def copy(self) -> FeatureViewSummary:
        return FeatureViewSummary(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            budget=self.budget,
            partition=self.partition,
            maximum=self.maximum,
            channel=self.channel,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_feature_view_summary(code: str, name: str) -> FeatureViewSummary:
    """Starts a feature view summary in status requested."""
    return FeatureViewSummary(
        code=code,
        name=name,
        checksum="",
        budget=0.0,
        partition="",
        maximum=0.0,
        channel="",
        phone="",
        duration_minutes=0,
        title="",
        status=FeatureViewSummaryStatus.REQUESTED,
    )


class FeatureViewSummaryRule(Protocol):
    """A rule a feature view summary must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewSummary) -> list[str]: ...


@dataclass
class FeatureViewSummaryRequiredNameRule:
    message: str

    def check(self, item: FeatureViewSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewSummaryRequiredPartitionRule:
    message: str

    def check(self, item: FeatureViewSummary) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewSummaryBudgetRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewSummary) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewSummaryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewSummary) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewSummaryValidator:
    """Runs every rule of a feature view summary."""

    rules: list[FeatureViewSummaryRule]

    def validate(self, item: FeatureViewSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_summary_validator() -> FeatureViewSummaryValidator:
    return FeatureViewSummaryValidator(
        rules=[FeatureViewSummaryRequiredNameRule(message="feature view summary needs a value"), FeatureViewSummaryRequiredPartitionRule(message="feature view summary needs an entry"), FeatureViewSummaryBudgetRangeRule(min=5.7, max=3973.4), FeatureViewSummaryMaximumRangeRule(min=5.4, max=3623.5)],
    )


class FeatureViewSummaryStore(Protocol):
    """Keeps feature view summaries by code."""

    def find(self, code: str) -> FeatureViewSummary | None: ...

    def save(self, item: FeatureViewSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewSummary]: ...


@dataclass
class MemoryFeatureViewSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewSummary]
    order: list[str]

    def find(self, code: str) -> FeatureViewSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewSummary) -> None:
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

    def list(self) -> list[FeatureViewSummary]:
        out: list[FeatureViewSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_summary_store() -> FeatureViewSummaryStore:
    return MemoryFeatureViewSummaryStore(items={}, order=[])


@dataclass
class CachedFeatureViewSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewSummaryStore
    entries: dict[str, FeatureViewSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewSummary]:
        return self.inner.list()


def new_cached_feature_view_summary_store(
    inner: MemoryFeatureViewSummaryStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewSummaryStore:
    return CachedFeatureViewSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewSummaryQuery:
    """Selects feature view summaries. Empty fields match all."""

    channel: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewSummary) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewSummary]) -> list[FeatureViewSummary]:
        matched: list[FeatureViewSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_summaries(
    store: FeatureViewSummaryStore,
    query: FeatureViewSummaryQuery,
) -> list[FeatureViewSummary]:
    return query.apply(store.list())


class FeatureViewSummaryAdjuster(Protocol):
    """One step of the feature view summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewSummary, value: float) -> float: ...


@dataclass
class FeatureViewSummaryBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: FeatureViewSummary, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class ChannelFeatureViewSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: FeatureViewSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFeatureViewSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFeatureViewSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredFeatureViewSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFeatureViewSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FeatureViewSummaryEngine:
    """Runs the feature view summary steps in order and keeps a trace of each."""

    steps: list[FeatureViewSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FeatureViewSummary) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[FeatureViewSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_feature_view_summary_engine() -> FeatureViewSummaryEngine:
    return FeatureViewSummaryEngine(
        steps=[FeatureViewSummaryBudgetOffsetAdjuster(weight=0.81), ChannelFeatureViewSummaryAdjuster(factors={"north": 0.91, "central": 1.36}), PercentFeatureViewSummaryAdjuster(percent=2.7), CapFeatureViewSummaryAdjuster(cap=19265.0), TieredFeatureViewSummaryAdjuster(bounds=[1355.0, 1754.0, 3268.0], rates=[0.96, 1.04, 1.1]), MinimumFeatureViewSummaryAdjuster(minimum=12.1)],
        trace=[],
        floor=3.9,
        ceiling=86081.0,
    )


@dataclass
class FeatureViewSummaryReport:
    """Totals of feature view summaries by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_feature_view_summary_report(
    title: str,
    items: list[FeatureViewSummary],
    clock: Clock,
) -> FeatureViewSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FeatureViewSummaryManager:
    """Moves feature view summaries through their life cycle and keeps a journal of what it did."""

    store: FeatureViewSummaryStore
    validator: FeatureViewSummaryValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view summary {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_feature_view_summary_manager(store: FeatureViewSummaryStore, clock: Clock) -> FeatureViewSummaryManager:
    return FeatureViewSummaryManager(
        store=store,
        validator=default_feature_view_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_summary_engine(),
    )


def normalize_feature_view_summary_code(code: str) -> str:
    """Puts a feature view summary code in its canonical FVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVS-"):
        return clean
    return f"FVS-{clean.replace(' ', '-')}"


def feature_view_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6433.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6433.0:
            break
        spent += amount
        accepted += 1
    return accepted


def feature_view_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
