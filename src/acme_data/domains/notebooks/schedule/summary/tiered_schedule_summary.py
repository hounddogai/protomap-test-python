"""Tiered schedule summaries: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredScheduleSummaryStatus(StrEnum):
    """Where a tiered schedule summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredScheduleSummary:
    """A tiered schedule summary. Its code is unique within a tenant."""

    code: str
    name: str
    pinned: bool
    created_at: int
    budget: float
    locale: str
    summary: str
    sequence: int
    dataset_id: str
    status: TieredScheduleSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredScheduleSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredScheduleSummaryStatus) -> bool:
        match self.status:
            case TieredScheduleSummaryStatus.NEW:
                return next_ == TieredScheduleSummaryStatus.RUNNING
            case TieredScheduleSummaryStatus.QUEUED:
                return next_ == TieredScheduleSummaryStatus.FAILED
            case TieredScheduleSummaryStatus.RUNNING:
                return next_ == TieredScheduleSummaryStatus.DONE
            case TieredScheduleSummaryStatus.DONE:
                match next_:
                    case TieredScheduleSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredScheduleSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schedule summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.created_at) * self.budget, 2)

    def copy(self) -> TieredScheduleSummary:
        return TieredScheduleSummary(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            created_at=self.created_at,
            budget=self.budget,
            locale=self.locale,
            summary=self.summary,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_schedule_summary(code: str, name: str) -> TieredScheduleSummary:
    """Starts a tiered schedule summary in status new."""
    return TieredScheduleSummary(
        code=code,
        name=name,
        pinned=False,
        created_at=0,
        budget=0.0,
        locale="",
        summary="",
        sequence=0,
        dataset_id="",
        status=TieredScheduleSummaryStatus.NEW,
    )


class TieredScheduleSummaryRule(Protocol):
    """A rule a tiered schedule summary must pass. Check returns its problems, or none."""

    def check(self, item: TieredScheduleSummary) -> list[str]: ...


@dataclass
class TieredScheduleSummaryBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TieredScheduleSummary) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class TieredScheduleSummaryNameLengthRule:
    max_length: int

    def check(self, item: TieredScheduleSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleSummaryRequiredNameRule:
    message: str

    def check(self, item: TieredScheduleSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleSummaryCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredScheduleSummary) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class TieredScheduleSummaryValidator:
    """Runs every rule of a tiered schedule summary."""

    rules: list[TieredScheduleSummaryRule]

    def validate(self, item: TieredScheduleSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredScheduleSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredScheduleSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schedule_summary_validator() -> TieredScheduleSummaryValidator:
    return TieredScheduleSummaryValidator(
        rules=[TieredScheduleSummaryBudgetRangeRule(min=6.3, max=4646.8), TieredScheduleSummaryNameLengthRule(max_length=255), TieredScheduleSummaryRequiredNameRule(message="tiered schedule summary needs a value"), TieredScheduleSummaryCreatedAtRangeRule(min=16, max=86400)],
    )


class TieredScheduleSummaryStore(Protocol):
    """Keeps tiered schedule summaries by code."""

    def find(self, code: str) -> TieredScheduleSummary | None: ...

    def save(self, item: TieredScheduleSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredScheduleSummary]: ...


@dataclass
class MemoryTieredScheduleSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredScheduleSummary]
    order: list[str]

    def find(self, code: str) -> TieredScheduleSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredScheduleSummary) -> None:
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

    def list(self) -> list[TieredScheduleSummary]:
        out: list[TieredScheduleSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schedule_summary_store() -> TieredScheduleSummaryStore:
    return MemoryTieredScheduleSummaryStore(items={}, order=[])


@dataclass
class CachedTieredScheduleSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredScheduleSummaryStore
    entries: dict[str, TieredScheduleSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredScheduleSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredScheduleSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredScheduleSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredScheduleSummary]:
        return self.inner.list()


def new_cached_tiered_schedule_summary_store(
    inner: MemoryTieredScheduleSummaryStore,
    ttl: int,
    clock: Clock,
) -> TieredScheduleSummaryStore:
    return CachedTieredScheduleSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredScheduleSummaryQuery:
    """Selects tiered schedule summaries. Empty fields match all."""

    locale: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredScheduleSummary) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredScheduleSummary]) -> list[TieredScheduleSummary]:
        matched: list[TieredScheduleSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schedule_summaries(
    store: TieredScheduleSummaryStore,
    query: TieredScheduleSummaryQuery,
) -> list[TieredScheduleSummary]:
    return query.apply(store.list())


class TieredScheduleSummaryStep(Protocol):
    """One step of the tiered schedule summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredScheduleSummary, value: float) -> float: ...


@dataclass
class PercentTieredScheduleSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredScheduleSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredScheduleSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredScheduleSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleTieredScheduleSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: TieredScheduleSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedTieredScheduleSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredScheduleSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduleSummaryEngine:
    """Runs the tiered schedule summary steps in order and keeps a trace of each."""

    steps: list[TieredScheduleSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredScheduleSummary) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredScheduleSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_schedule_summary_engine(flags: Registry) -> TieredScheduleSummaryEngine:
    return TieredScheduleSummaryEngine(
        steps=[PercentTieredScheduleSummaryAdjuster(percent=-5.8), MinimumTieredScheduleSummaryAdjuster(minimum=7.8), LocaleTieredScheduleSummaryAdjuster(factors={"west": 1.24}), FlaggedTieredScheduleSummaryAdjuster(flags=flags, flag="tiered-schedule-summary-global", percent=5.2)],
        trace=[],
        floor=1.6,
        ceiling=63522.4,
    )


@dataclass
class TieredScheduleSummaryView:
    """How screens and exports show a tiered schedule summary."""

    code: str
    name: str
    pinned_text: str
    created_at_text: str
    budget_text: str
    locale_text: str
    summary: str
    sequence: str
    dataset_id_text: str
    status_label: str


def to_tiered_schedule_summary_view(item: TieredScheduleSummary) -> TieredScheduleSummaryView:
    return TieredScheduleSummaryView(
        code=item.code,
        name=truncate(item.name, 40),
        pinned_text=f"{item.pinned}",
        created_at_text=str(item.created_at),
        budget_text=format(item.budget, ".2f"),
        locale_text=item.locale,
        summary=item.summary,
        sequence=str(item.sequence),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_schedule_summary_views(items: list[TieredScheduleSummary]) -> list[TieredScheduleSummaryView]:
    views: list[TieredScheduleSummaryView] = []
    for item in items:
        views.append(to_tiered_schedule_summary_view(item))
    return views


def sum_tiered_schedule_summary_view(view: TieredScheduleSummaryView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_budget = float(view.budget_text)
    parsed_sequence = int(view.sequence)
    return float(parsed_created_at) + parsed_budget + float(parsed_sequence)


@dataclass
class TieredScheduleSummaryReport:
    """Totals of tiered schedule summaries by locale."""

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


def build_tiered_schedule_summary_report(
    title: str,
    items: list[TieredScheduleSummary],
    clock: Clock,
) -> TieredScheduleSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TieredScheduleSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredScheduleSummaryService:
    """Moves tiered schedule summaries through their life cycle and keeps a journal of what it did."""

    store: TieredScheduleSummaryStore
    validator: TieredScheduleSummaryValidator
    clock: Clock
    journal: list[str]
    engine: TieredScheduleSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schedule summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredScheduleSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schedule summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredScheduleSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schedule summary {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_schedule_summary_service(
    store: TieredScheduleSummaryStore,
    clock: Clock,
    flags: Registry,
) -> TieredScheduleSummaryService:
    return TieredScheduleSummaryService(
        store=store,
        validator=default_tiered_schedule_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_schedule_summary_engine(flags),
    )


def tiered_schedule_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68571.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68571.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_schedule_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def tiered_schedule_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_tiered_schedule_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
