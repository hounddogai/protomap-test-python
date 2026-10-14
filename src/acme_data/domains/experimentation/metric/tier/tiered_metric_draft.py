"""Tiered metric drafts: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.item.metric_batch import metric_batch_bucket
from acme_data.domains.experimentation.metric.item.metric_snapshot import MetricSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredMetricDraftStatus(StrEnum):
    """Where a tiered metric draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredMetricDraft:
    """A tiered metric draft as the metric team keeps it."""

    code: str
    label: str
    margin: float
    cost: float
    batch_size: int
    phone: str
    active: bool
    accuracy: float
    model_id: str
    budget: float
    updated_at: int
    status: TieredMetricDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMetricDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredMetricDraftStatus) -> bool:
        match self.status:
            case TieredMetricDraftStatus.NEW:
                match next_:
                    case TieredMetricDraftStatus.QUEUED:
                        return True
                return False
            case TieredMetricDraftStatus.QUEUED:
                return next_ == TieredMetricDraftStatus.RUNNING
            case TieredMetricDraftStatus.RUNNING:
                match next_:
                    case TieredMetricDraftStatus.DONE | TieredMetricDraftStatus.FAILED:
                        return True
                return False
            case TieredMetricDraftStatus.DONE:
                return next_ == TieredMetricDraftStatus.FAILED
        return False

    def move_to(self, next_: TieredMetricDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered metric draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) - self.cost, 2)

    def copy(self) -> TieredMetricDraft:
        return TieredMetricDraft(
            code=self.code,
            label=self.label,
            margin=self.margin,
            cost=self.cost,
            batch_size=self.batch_size,
            phone=self.phone,
            active=self.active,
            accuracy=self.accuracy,
            model_id=self.model_id,
            budget=self.budget,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_metric_draft(code: str, label: str) -> TieredMetricDraft:
    """Starts a tiered metric draft in status new."""
    return TieredMetricDraft(
        code=code,
        label=label,
        margin=0.0,
        cost=0.0,
        batch_size=0,
        phone="",
        active=False,
        accuracy=0.0,
        model_id="",
        budget=0.0,
        updated_at=0,
        status=TieredMetricDraftStatus.NEW,
    )


class TieredMetricDraftRule(Protocol):
    """A rule a tiered metric draft must pass. Check returns its problems, or none."""

    def check(self, item: TieredMetricDraft) -> list[str]: ...


@dataclass
class TieredMetricDraftMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredMetricDraft) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredMetricDraftModelIdLengthRule:
    max_length: int

    def check(self, item: TieredMetricDraft) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMetricDraftRequiredCodeRule:
    message: str

    def check(self, item: TieredMetricDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMetricDraftValidator:
    """Runs every rule of a tiered metric draft."""

    rules: list[TieredMetricDraftRule]

    def validate(self, item: TieredMetricDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredMetricDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMetricDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_metric_draft_validator() -> TieredMetricDraftValidator:
    return TieredMetricDraftValidator(
        rules=[TieredMetricDraftMarginRangeRule(min=0.1, max=2274.9), TieredMetricDraftModelIdLengthRule(max_length=64), TieredMetricDraftRequiredCodeRule(message="tiered metric draft needs this field")],
    )


class TieredMetricDraftStore(Protocol):
    """Keeps tiered metric drafts by code."""

    def find(self, code: str) -> TieredMetricDraft | None: ...

    def save(self, item: TieredMetricDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMetricDraft]: ...


@dataclass
class MemoryTieredMetricDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMetricDraft]
    order: list[str]

    def find(self, code: str) -> TieredMetricDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMetricDraft) -> None:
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

    def list(self) -> list[TieredMetricDraft]:
        out: list[TieredMetricDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_metric_draft_store() -> TieredMetricDraftStore:
    return MemoryTieredMetricDraftStore(items={}, order=[])


@dataclass
class CachedTieredMetricDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMetricDraftStore
    entries: dict[str, TieredMetricDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMetricDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMetricDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMetricDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMetricDraft]:
        return self.inner.list()


def new_cached_tiered_metric_draft_store(
    inner: MemoryTieredMetricDraftStore,
    ttl: int,
    clock: Clock,
) -> TieredMetricDraftStore:
    return CachedTieredMetricDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredMetricDraftQuery:
    """Selects tiered metric drafts. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMetricDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMetricDraft]) -> list[TieredMetricDraft]:
        matched: list[TieredMetricDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_metric_drafts(
    store: TieredMetricDraftStore,
    query: TieredMetricDraftQuery,
) -> list[TieredMetricDraft]:
    return query.apply(store.list())


class TieredMetricDraftAdjuster(Protocol):
    """One step of the tiered metric draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMetricDraft, value: float) -> float: ...


@dataclass
class PercentTieredMetricDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMetricDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredMetricDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredMetricDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredMetricDraftMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: TieredMetricDraft, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class TieredMetricDraftEngine:
    """Runs the tiered metric draft steps in order and keeps a trace of each."""

    steps: list[TieredMetricDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredMetricDraft) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[TieredMetricDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_metric_draft_engine() -> TieredMetricDraftEngine:
    return TieredMetricDraftEngine(
        steps=[PercentTieredMetricDraftAdjuster(percent=11.7), TieredTieredMetricDraftAdjuster(bounds=[1243.0, 2437.0, 3321.0, 6031.0], rates=[1.02, 0.8, 0.99, 0.82]), TieredMetricDraftMarginOffsetAdjuster(weight=0.98)],
        trace=[],
        floor=4.4,
        ceiling=50073.9,
    )


@dataclass
class TieredMetricDraftView:
    """How screens and exports show a tiered metric draft."""

    code_text: str
    label: str
    margin_text: str
    cost: str
    batch_size: str
    phone: str
    active_text: str
    accuracy_text: str
    model_id: str
    budget: str
    updated_at_text: str
    status_label: str


def to_tiered_metric_draft_view(item: TieredMetricDraft) -> TieredMetricDraftView:
    return TieredMetricDraftView(
        code_text=item.code,
        label=item.label,
        margin_text=format(item.margin, ".2f"),
        cost=format(item.cost, ".2f"),
        batch_size=str(item.batch_size),
        phone=item.phone,
        active_text=f"{item.active}",
        accuracy_text=format(item.accuracy, ".2f"),
        model_id=truncate(item.model_id, 40),
        budget=format(item.budget, ".2f"),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_metric_draft_views(items: list[TieredMetricDraft]) -> list[TieredMetricDraftView]:
    views: list[TieredMetricDraftView] = []
    for item in items:
        views.append(to_tiered_metric_draft_view(item))
    return views


def sum_tiered_metric_draft_view(view: TieredMetricDraftView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_cost = float(view.cost)
    parsed_batch_size = int(view.batch_size)
    return parsed_margin + parsed_cost + float(parsed_batch_size)


@dataclass
class TieredMetricDraftReport:
    """Totals of tiered metric drafts by label."""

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


def build_tiered_metric_draft_report(
    title: str,
    items: list[TieredMetricDraft],
    clock: Clock,
) -> TieredMetricDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TieredMetricDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredMetricDraftWorkflow:
    """Moves tiered metric drafts through their life cycle and keeps a journal of what it did."""

    store: TieredMetricDraftStore
    validator: TieredMetricDraftValidator
    clock: Clock
    journal: list[str]
    engine: TieredMetricDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered metric draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMetricDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered metric draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMetricDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered metric draft {code} not found")
        result = self.engine.price(item)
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


def new_tiered_metric_draft_workflow(store: TieredMetricDraftStore, clock: Clock) -> TieredMetricDraftWorkflow:
    return TieredMetricDraftWorkflow(
        store=store,
        validator=default_tiered_metric_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_metric_draft_engine(),
    )


def tiered_metric_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tiered_metric_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-metric-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_metric_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_metric_snapshots_for_draft(items: list[MetricSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_tiered_metric_drafts_from_snapshot(items: list[MetricSnapshot]) -> list[TieredMetricDraft]:
    out: list[TieredMetricDraft] = []
    for item in items:
        derived = new_tiered_metric_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_tiered_metric_draft(item: TieredMetricDraft) -> str:
    return metric_batch_bucket(item.projected_exposure())
