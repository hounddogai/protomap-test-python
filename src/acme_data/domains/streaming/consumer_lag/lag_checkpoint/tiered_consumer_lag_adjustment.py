"""Tiered consumer lag adjustments: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredConsumerLagAdjustmentStatus(StrEnum):
    """Where a tiered consumer lag adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredConsumerLagAdjustment:
    """A tiered consumer lag adjustment as the consumer lag team keeps it."""

    code: str
    label: str
    segment: str
    archived: bool
    rate: float
    model_id: str
    active: bool
    name: str
    threshold: float
    status: TieredConsumerLagAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConsumerLagAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredConsumerLagAdjustmentStatus) -> bool:
        match self.status:
            case TieredConsumerLagAdjustmentStatus.NEW:
                match next_:
                    case TieredConsumerLagAdjustmentStatus.QUEUED:
                        return True
                return False
            case TieredConsumerLagAdjustmentStatus.QUEUED:
                return next_ == TieredConsumerLagAdjustmentStatus.RUNNING
            case TieredConsumerLagAdjustmentStatus.RUNNING:
                return next_ == TieredConsumerLagAdjustmentStatus.FAILED
            case TieredConsumerLagAdjustmentStatus.DONE:
                match next_:
                    case TieredConsumerLagAdjustmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredConsumerLagAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered consumer lag adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered consumer lag adjustment'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.threshold + self.rate, 2)

    def copy(self) -> TieredConsumerLagAdjustment:
        return TieredConsumerLagAdjustment(
            code=self.code,
            label=self.label,
            segment=self.segment,
            archived=self.archived,
            rate=self.rate,
            model_id=self.model_id,
            active=self.active,
            name=self.name,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_consumer_lag_adjustment(code: str, label: str) -> TieredConsumerLagAdjustment:
    """Starts a tiered consumer lag adjustment in status new."""
    return TieredConsumerLagAdjustment(
        code=code,
        label=label,
        segment="",
        archived=False,
        rate=0.0,
        model_id="",
        active=False,
        name="",
        threshold=0.0,
        status=TieredConsumerLagAdjustmentStatus.NEW,
    )


class TieredConsumerLagAdjustmentRule(Protocol):
    """A rule a tiered consumer lag adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TieredConsumerLagAdjustment) -> list[str]: ...


@dataclass
class TieredConsumerLagAdjustmentModelIdLengthRule:
    max_length: int

    def check(self, item: TieredConsumerLagAdjustment) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConsumerLagAdjustmentArchivedGuardRule:
    limit: float

    def check(self, item: TieredConsumerLagAdjustment) -> list[str]:
        if item.archived and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredConsumerLagAdjustmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: TieredConsumerLagAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class TieredConsumerLagAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: TieredConsumerLagAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredConsumerLagAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: TieredConsumerLagAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConsumerLagAdjustmentValidator:
    """Runs every rule of a tiered consumer lag adjustment."""

    rules: list[TieredConsumerLagAdjustmentRule]

    def validate(self, item: TieredConsumerLagAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredConsumerLagAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConsumerLagAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_consumer_lag_adjustment_validator() -> TieredConsumerLagAdjustmentValidator:
    return TieredConsumerLagAdjustmentValidator(
        rules=[TieredConsumerLagAdjustmentModelIdLengthRule(max_length=32), TieredConsumerLagAdjustmentArchivedGuardRule(limit=2.4), TieredConsumerLagAdjustmentAllowedNameRule(allowed=["fallback"]), TieredConsumerLagAdjustmentCodePrefixRule(prefix="REF"), TieredConsumerLagAdjustmentCodeLengthRule(max_length=16)],
    )


class TieredConsumerLagAdjustmentStore(Protocol):
    """Keeps tiered consumer lag adjustments by code."""

    def find(self, code: str) -> TieredConsumerLagAdjustment | None: ...

    def save(self, item: TieredConsumerLagAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConsumerLagAdjustment]: ...


@dataclass
class MemoryTieredConsumerLagAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConsumerLagAdjustment]
    order: list[str]

    def find(self, code: str) -> TieredConsumerLagAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConsumerLagAdjustment) -> None:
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

    def list(self) -> list[TieredConsumerLagAdjustment]:
        out: list[TieredConsumerLagAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_consumer_lag_adjustment_store() -> TieredConsumerLagAdjustmentStore:
    return MemoryTieredConsumerLagAdjustmentStore(items={}, order=[])


@dataclass
class CachedTieredConsumerLagAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConsumerLagAdjustmentStore
    entries: dict[str, TieredConsumerLagAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConsumerLagAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConsumerLagAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConsumerLagAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConsumerLagAdjustment]:
        return self.inner.list()


def new_cached_tiered_consumer_lag_adjustment_store(
    inner: MemoryTieredConsumerLagAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> TieredConsumerLagAdjustmentStore:
    return CachedTieredConsumerLagAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConsumerLagAdjustmentQuery:
    """Selects tiered consumer lag adjustments. Empty fields match all."""

    segment: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConsumerLagAdjustment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConsumerLagAdjustment]) -> list[TieredConsumerLagAdjustment]:
        matched: list[TieredConsumerLagAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_consumer_lag_adjustments(
    store: TieredConsumerLagAdjustmentStore,
    query: TieredConsumerLagAdjustmentQuery,
) -> list[TieredConsumerLagAdjustment]:
    return query.apply(store.list())


class TieredConsumerLagAdjustmentStep(Protocol):
    """One step of the tiered consumer lag adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredConsumerLagAdjustment, value: float) -> float: ...


@dataclass
class TieredTieredConsumerLagAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredConsumerLagAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredConsumerLagAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredConsumerLagAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredConsumerLagAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredConsumerLagAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsumerLagAdjustmentEngine:
    """Runs the tiered consumer lag adjustment steps in order and keeps a trace of each."""

    steps: list[TieredConsumerLagAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredConsumerLagAdjustment) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[TieredConsumerLagAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_consumer_lag_adjustment_engine(flags: Registry) -> TieredConsumerLagAdjustmentEngine:
    return TieredConsumerLagAdjustmentEngine(
        steps=[TieredTieredConsumerLagAdjustmentAdjuster(bounds=[941.0, 7952.0], rates=[1.06, 1.15]), RoundingTieredConsumerLagAdjustmentAdjuster(step=5.0), FlaggedTieredConsumerLagAdjustmentAdjuster(flags=flags, flag="tiered-consumer-lag-adjustment-capped", percent=4.2)],
        trace=[],
        floor=2.9,
        ceiling=46884.5,
    )


@dataclass
class TieredConsumerLagAdjustmentView:
    """How screens and exports show a tiered consumer lag adjustment."""

    code: str
    label_text: str
    segment: str
    archived: str
    rate: str
    model_id: str
    active_text: str
    name: str
    threshold: str
    status_label: str


def to_tiered_consumer_lag_adjustment_view(item: TieredConsumerLagAdjustment) -> TieredConsumerLagAdjustmentView:
    return TieredConsumerLagAdjustmentView(
        code=item.code,
        label_text=item.label,
        segment=item.segment,
        archived=f"{item.archived}",
        rate=format(item.rate, ".2f"),
        model_id=item.model_id,
        active_text=f"{item.active}",
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_consumer_lag_adjustment_views(
    items: list[TieredConsumerLagAdjustment],
) -> list[TieredConsumerLagAdjustmentView]:
    views: list[TieredConsumerLagAdjustmentView] = []
    for item in items:
        views.append(to_tiered_consumer_lag_adjustment_view(item))
    return views


def sum_tiered_consumer_lag_adjustment_view(view: TieredConsumerLagAdjustmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_threshold = float(view.threshold)
    return parsed_rate + parsed_threshold


@dataclass
class TieredConsumerLagAdjustmentReport:
    """Totals of tiered consumer lag adjustments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_tiered_consumer_lag_adjustment_report(
    title: str,
    items: list[TieredConsumerLagAdjustment],
    clock: Clock,
) -> TieredConsumerLagAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredConsumerLagAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredConsumerLagAdjustmentWorkflow:
    """Moves tiered consumer lag adjustments through their life cycle and keeps a journal of what it did."""

    store: TieredConsumerLagAdjustmentStore
    validator: TieredConsumerLagAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: TieredConsumerLagAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered consumer lag adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredConsumerLagAdjustmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered consumer lag adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredConsumerLagAdjustmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered consumer lag adjustment {code} not found")
        result = self.engine.run(item)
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


def new_tiered_consumer_lag_adjustment_workflow(
    store: TieredConsumerLagAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> TieredConsumerLagAdjustmentWorkflow:
    return TieredConsumerLagAdjustmentWorkflow(
        store=store,
        validator=default_tiered_consumer_lag_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_consumer_lag_adjustment_engine(flags),
    )


def merge_tiered_consumer_lag_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_consumer_lag_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def tiered_consumer_lag_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_tiered_consumer_lag_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-consumer-lag-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
