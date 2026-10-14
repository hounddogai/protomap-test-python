"""Consumer lag summaries: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.strict_topic_exception.regional_topic_exception import (
    regional_topic_exception_weight,
)
from acme_data.domains.streaming.topic.strict_topic_exception.topic_digest import TopicDigest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagSummaryStatus(StrEnum):
    """Where a consumer lag summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConsumerLagSummary:
    """One consumer lag summary, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    label: str
    ends_at: int
    phone: str
    category: str
    weight: float
    timezone: str
    description: str
    status: ConsumerLagSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagSummaryStatus) -> bool:
        match self.status:
            case ConsumerLagSummaryStatus.NEW:
                match next_:
                    case ConsumerLagSummaryStatus.RUNNING:
                        return True
                return False
            case ConsumerLagSummaryStatus.QUEUED:
                return next_ == ConsumerLagSummaryStatus.RUNNING or next_ == ConsumerLagSummaryStatus.FAILED
            case ConsumerLagSummaryStatus.RUNNING:
                match next_:
                    case ConsumerLagSummaryStatus.DONE | ConsumerLagSummaryStatus.FAILED:
                        return True
                return False
            case ConsumerLagSummaryStatus.DONE:
                match next_:
                    case ConsumerLagSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) + self.weight, 2)

    def copy(self) -> ConsumerLagSummary:
        return ConsumerLagSummary(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            label=self.label,
            ends_at=self.ends_at,
            phone=self.phone,
            category=self.category,
            weight=self.weight,
            timezone=self.timezone,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consumer_lag_summary(code: str, name: str) -> ConsumerLagSummary:
    """Starts a consumer lag summary in status new."""
    return ConsumerLagSummary(
        code=code,
        name=name,
        sequence=0,
        label="",
        ends_at=0,
        phone="",
        category="",
        weight=0.0,
        timezone="",
        description="",
        status=ConsumerLagSummaryStatus.NEW,
    )


class ConsumerLagSummaryRule(Protocol):
    """A rule a consumer lag summary must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagSummary) -> list[str]: ...


@dataclass
class ConsumerLagSummaryRequiredPhoneRule:
    message: str

    def check(self, item: ConsumerLagSummary) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagSummaryLabelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagSummaryRequiredNameRule:
    message: str

    def check(self, item: ConsumerLagSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagSummaryValidator:
    """Runs every rule of a consumer lag summary."""

    rules: list[ConsumerLagSummaryRule]

    def validate(self, item: ConsumerLagSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_summary_validator() -> ConsumerLagSummaryValidator:
    return ConsumerLagSummaryValidator(
        rules=[ConsumerLagSummaryRequiredPhoneRule(message="consumer lag summary needs an entry"), ConsumerLagSummaryLabelLengthRule(max_length=1000), ConsumerLagSummaryRequiredNameRule(message="consumer lag summary needs an entry"), ConsumerLagSummaryCodePrefixRule(prefix="X")],
    )


class ConsumerLagSummaryStore(Protocol):
    """Keeps consumer lag summaries by code."""

    def find(self, code: str) -> ConsumerLagSummary | None: ...

    def save(self, item: ConsumerLagSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagSummary]: ...


@dataclass
class MemoryConsumerLagSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagSummary]
    order: list[str]

    def find(self, code: str) -> ConsumerLagSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagSummary) -> None:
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

    def list(self) -> list[ConsumerLagSummary]:
        out: list[ConsumerLagSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_summary_store() -> ConsumerLagSummaryStore:
    return MemoryConsumerLagSummaryStore(items={}, order=[])


@dataclass
class CachedConsumerLagSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagSummaryStore
    entries: dict[str, ConsumerLagSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagSummary]:
        return self.inner.list()


def new_cached_consumer_lag_summary_store(
    inner: MemoryConsumerLagSummaryStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagSummaryStore:
    return CachedConsumerLagSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagSummaryQuery:
    """Selects consumer lag summaries. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagSummary) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagSummary]) -> list[ConsumerLagSummary]:
        matched: list[ConsumerLagSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_summaries(
    store: ConsumerLagSummaryStore,
    query: ConsumerLagSummaryQuery,
) -> list[ConsumerLagSummary]:
    return query.apply(store.list())


class ConsumerLagSummaryStep(Protocol):
    """One step of the consumer lag summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagSummary, value: float) -> float: ...


@dataclass
class RoundingConsumerLagSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryConsumerLagSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ConsumerLagSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConsumerLagSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedConsumerLagSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagSummaryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ConsumerLagSummary, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class CapConsumerLagSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsumerLagSummaryEngine:
    """Runs the consumer lag summary steps in order and keeps a trace of each."""

    steps: list[ConsumerLagSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsumerLagSummary) -> float:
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

    def evaluate_all(self, items: list[ConsumerLagSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consumer_lag_summary_engine(flags: Registry) -> ConsumerLagSummaryEngine:
    return ConsumerLagSummaryEngine(
        steps=[RoundingConsumerLagSummaryAdjuster(step=1.0), CategoryConsumerLagSummaryAdjuster(factors={"east": 0.85, "central": 1.35, "north": 1.05}), TieredConsumerLagSummaryAdjuster(bounds=[1509.0, 2728.0, 4542.0, 5352.0], rates=[0.96, 0.94, 0.83, 0.86]), FlaggedConsumerLagSummaryAdjuster(flags=flags, flag="consumer-lag-summary-adaptive", percent=-1.3), ConsumerLagSummaryWeightOffsetAdjuster(weight=1.48), CapConsumerLagSummaryAdjuster(cap=14741.0)],
        trace=[],
        floor=0.2,
        ceiling=51168.6,
    )


@dataclass
class ConsumerLagSummaryView:
    """How screens and exports show a consumer lag summary."""

    code: str
    name: str
    sequence: str
    label_text: str
    ends_at_text: str
    phone: str
    category: str
    weight_text: str
    timezone: str
    description_text: str
    status_label: str


def to_consumer_lag_summary_view(item: ConsumerLagSummary) -> ConsumerLagSummaryView:
    return ConsumerLagSummaryView(
        code=truncate(item.code, 120),
        name=item.name,
        sequence=str(item.sequence),
        label_text=truncate(item.label, 120),
        ends_at_text=str(item.ends_at),
        phone=item.phone,
        category=item.category,
        weight_text=format(item.weight, ".2f"),
        timezone=item.timezone,
        description_text=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_summary_views(items: list[ConsumerLagSummary]) -> list[ConsumerLagSummaryView]:
    views: list[ConsumerLagSummaryView] = []
    for item in items:
        views.append(to_consumer_lag_summary_view(item))
    return views


def sum_consumer_lag_summary_view(view: ConsumerLagSummaryView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_ends_at = int(view.ends_at_text)
    parsed_weight = float(view.weight_text)
    return float(parsed_sequence) + float(parsed_ends_at) + parsed_weight


@dataclass
class ConsumerLagSummaryReport:
    """Totals of consumer lag summaries by category."""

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


def build_consumer_lag_summary_report(
    title: str,
    items: list[ConsumerLagSummary],
    clock: Clock,
) -> ConsumerLagSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsumerLagSummaryManager:
    """Moves consumer lag summaries through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagSummaryStore
    validator: ConsumerLagSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag summary {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_consumer_lag_summary_manager(
    store: ConsumerLagSummaryStore,
    clock: Clock,
    flags: Registry,
) -> ConsumerLagSummaryManager:
    return ConsumerLagSummaryManager(
        store=store,
        validator=default_consumer_lag_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_summary_engine(flags),
    )


def consumer_lag_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consumer_lag_summary_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_consumer_lag_summary(score: float) -> str:
    """Names the band a consumer lag summary score falls in."""
    if score < 24.3:
        return "minimal"
    if score < 26.5:
        return "low"
    if score < 59.5:
        return "critical"
    if score < 60.2:
        return "ok"
    return "high"


def summarize_topic_digests_for_summary(items: list[TopicDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_consumer_lag_summaries_from_digest(items: list[TopicDigest]) -> list[ConsumerLagSummary]:
    out: list[ConsumerLagSummary] = []
    for item in items:
        derived = new_consumer_lag_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_consumer_lag_summary(item: ConsumerLagSummary) -> float:
    return regional_topic_exception_weight(1, True)
