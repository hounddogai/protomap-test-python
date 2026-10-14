"""Export summaries: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportSummaryStatus(StrEnum):
    """Where a export summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExportSummary:
    """A export summary as the export team keeps it."""

    code: str
    name: str
    description: str
    amount: float
    watermark: int
    column: str
    feature_name: str
    status: ExportSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExportSummaryStatus) -> bool:
        match self.status:
            case ExportSummaryStatus.OPEN:
                match next_:
                    case ExportSummaryStatus.REOPENED:
                        return True
                return False
            case ExportSummaryStatus.IN_REVIEW:
                return next_ == ExportSummaryStatus.RESOLVED or next_ == ExportSummaryStatus.ARCHIVED
            case ExportSummaryStatus.RESOLVED:
                return next_ == ExportSummaryStatus.REOPENED or next_ == ExportSummaryStatus.ARCHIVED
            case ExportSummaryStatus.REOPENED:
                return next_ == ExportSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: ExportSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(self.amount - float(self.watermark), 2)

    def copy(self) -> ExportSummary:
        return ExportSummary(
            code=self.code,
            name=self.name,
            description=self.description,
            amount=self.amount,
            watermark=self.watermark,
            column=self.column,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_summary(code: str, name: str) -> ExportSummary:
    """Starts a export summary in status open."""
    return ExportSummary(
        code=code,
        name=name,
        description="",
        amount=0.0,
        watermark=0,
        column="",
        feature_name="",
        status=ExportSummaryStatus.OPEN,
    )


class ExportSummaryRule(Protocol):
    """A rule a export summary must pass. Check returns its problems, or none."""

    def check(self, item: ExportSummary) -> list[str]: ...


@dataclass
class ExportSummaryRequiredColumnRule:
    message: str

    def check(self, item: ExportSummary) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportSummaryAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: ExportSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is inconsistent"]
        return []


@dataclass
class ExportSummaryWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ExportSummary) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportSummaryColumnLengthRule:
    max_length: int

    def check(self, item: ExportSummary) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportSummaryValidator:
    """Runs every rule of a export summary."""

    rules: list[ExportSummaryRule]

    def validate(self, item: ExportSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_summary_validator() -> ExportSummaryValidator:
    return ExportSummaryValidator(
        rules=[ExportSummaryRequiredColumnRule(message="export summary needs this field"), ExportSummaryAllowedFeatureNameRule(allowed=["adaptive"]), ExportSummaryWatermarkRangeRule(min=16, max=64), ExportSummaryColumnLengthRule(max_length=32)],
    )


class ExportSummaryStore(Protocol):
    """Keeps export summaries by code."""

    def find(self, code: str) -> ExportSummary | None: ...

    def save(self, item: ExportSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportSummary]: ...


@dataclass
class MemoryExportSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportSummary]
    order: list[str]

    def find(self, code: str) -> ExportSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportSummary) -> None:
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

    def list(self) -> list[ExportSummary]:
        out: list[ExportSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_summary_store() -> ExportSummaryStore:
    return MemoryExportSummaryStore(items={}, order=[])


@dataclass
class CachedExportSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportSummaryStore
    entries: dict[str, ExportSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportSummary]:
        return self.inner.list()


def new_cached_export_summary_store(inner: MemoryExportSummaryStore, ttl: int, clock: Clock) -> ExportSummaryStore:
    return CachedExportSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportSummaryQuery:
    """Selects export summaries. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportSummary]) -> list[ExportSummary]:
        matched: list[ExportSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_summaries(store: ExportSummaryStore, query: ExportSummaryQuery) -> list[ExportSummary]:
    return query.apply(store.list())


class ExportSummaryStep(Protocol):
    """One step of the export summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportSummary, value: float) -> float: ...


@dataclass
class TieredExportSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExportSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExportSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportSummaryEngine:
    """Runs the export summary steps in order and keeps a trace of each."""

    steps: list[ExportSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportSummary) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_summary_engine() -> ExportSummaryEngine:
    return ExportSummaryEngine(
        steps=[TieredExportSummaryAdjuster(bounds=[1412.0, 1985.0, 5853.0, 9469.0], rates=[0.84, 0.84, 0.86, 1.1]), CapExportSummaryAdjuster(cap=36019.0), PercentExportSummaryAdjuster(percent=15.4)],
        trace=[],
        floor=4.0,
        ceiling=71489.3,
    )


@dataclass
class ExportSummaryReport:
    """Totals of export summaries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_export_summary_report(title: str, items: list[ExportSummary], clock: Clock) -> ExportSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ExportSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportSummaryWorkflow:
    """Moves export summaries through their life cycle and keeps a journal of what it did."""

    store: ExportSummaryStore
    validator: ExportSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ExportSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export summary {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_export_summary_workflow(store: ExportSummaryStore, clock: Clock) -> ExportSummaryWorkflow:
    return ExportSummaryWorkflow(
        store=store,
        validator=default_export_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_export_summary_engine(),
    )


def export_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_export_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def export_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_export_summary_code(code: str) -> str:
    """Puts a export summary code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"
