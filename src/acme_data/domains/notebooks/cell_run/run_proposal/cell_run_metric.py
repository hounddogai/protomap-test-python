"""Cell run metrics: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_claim.lenient_notebook_claim import (
    LenientNotebookClaim,
    normalize_lenient_notebook_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CellRunMetricStatus(StrEnum):
    """Where a cell run metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunMetric:
    """The record of a cell run metric and its current status."""

    code: str
    title: str
    archived: bool
    summary: str
    discount: float
    version: int
    status: CellRunMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunMetricStatus) -> bool:
        match self.status:
            case CellRunMetricStatus.OPEN:
                match next_:
                    case CellRunMetricStatus.IN_REVIEW | CellRunMetricStatus.RESOLVED:
                        return True
                return False
            case CellRunMetricStatus.IN_REVIEW:
                match next_:
                    case CellRunMetricStatus.REOPENED:
                        return True
                return False
            case CellRunMetricStatus.RESOLVED:
                match next_:
                    case CellRunMetricStatus.ARCHIVED:
                        return True
                return False
            case CellRunMetricStatus.REOPENED:
                match next_:
                    case CellRunMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.version) + self.discount, 2)

    def copy(self) -> CellRunMetric:
        return CellRunMetric(
            code=self.code,
            title=self.title,
            archived=self.archived,
            summary=self.summary,
            discount=self.discount,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cell_run_metric(code: str, title: str) -> CellRunMetric:
    """Starts a cell run metric in status open."""
    return CellRunMetric(
        code=code,
        title=title,
        archived=False,
        summary="",
        discount=0.0,
        version=0,
        status=CellRunMetricStatus.OPEN,
    )


class CellRunMetricRule(Protocol):
    """A rule a cell run metric must pass. Check returns its problems, or none."""

    def check(self, item: CellRunMetric) -> list[str]: ...


@dataclass
class CellRunMetricRequiredTitleRule:
    message: str

    def check(self, item: CellRunMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunMetricTitleLengthRule:
    max_length: int

    def check(self, item: CellRunMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunMetricRequiredSummaryRule:
    message: str

    def check(self, item: CellRunMetric) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunMetricCodePrefixRule:
    prefix: str

    def check(self, item: CellRunMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunMetricValidator:
    """Runs every rule of a cell run metric."""

    rules: list[CellRunMetricRule]

    def validate(self, item: CellRunMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_metric_validator() -> CellRunMetricValidator:
    return CellRunMetricValidator(
        rules=[CellRunMetricRequiredTitleRule(message="cell run metric needs an entry"), CellRunMetricTitleLengthRule(max_length=32), CellRunMetricRequiredSummaryRule(message="cell run metric needs an entry"), CellRunMetricCodePrefixRule(prefix="ACM")],
    )


class CellRunMetricStore(Protocol):
    """Keeps cell run metrics by code."""

    def find(self, code: str) -> CellRunMetric | None: ...

    def save(self, item: CellRunMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunMetric]: ...


@dataclass
class MemoryCellRunMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunMetric]
    order: list[str]

    def find(self, code: str) -> CellRunMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunMetric) -> None:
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

    def list(self) -> list[CellRunMetric]:
        out: list[CellRunMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_metric_store() -> CellRunMetricStore:
    return MemoryCellRunMetricStore(items={}, order=[])


@dataclass
class CachedCellRunMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunMetricStore
    entries: dict[str, CellRunMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunMetric]:
        return self.inner.list()


def new_cached_cell_run_metric_store(inner: MemoryCellRunMetricStore, ttl: int, clock: Clock) -> CellRunMetricStore:
    return CachedCellRunMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunMetricQuery:
    """Selects cell run metrics. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunMetric]) -> list[CellRunMetric]:
        matched: list[CellRunMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_metrics(store: CellRunMetricStore, query: CellRunMetricQuery) -> list[CellRunMetric]:
    return query.apply(store.list())


class CellRunMetricFactor(Protocol):
    """One step of the cell run metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunMetric, value: float) -> float: ...


@dataclass
class PercentCellRunMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCellRunMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCellRunMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCellRunMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleCellRunMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CellRunMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CellRunMetricEngine:
    """Runs the cell run metric steps in order and keeps a trace of each."""

    steps: list[CellRunMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunMetric) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_metric_engine(flags: Registry) -> CellRunMetricEngine:
    return CellRunMetricEngine(
        steps=[PercentCellRunMetricAdjuster(percent=12.0), FlaggedCellRunMetricAdjuster(flags=flags, flag="cell-run-metric-rolling", percent=-9.6), RoundingCellRunMetricAdjuster(step=5.0), MinimumCellRunMetricAdjuster(minimum=3.7), TitleCellRunMetricAdjuster(factors={"central": 0.86})],
        trace=[],
        floor=1.0,
        ceiling=67781.5,
    )


@dataclass
class CellRunMetricManager:
    """Moves cell run metrics through their life cycle and keeps a journal of what it did."""

    store: CellRunMetricStore
    validator: CellRunMetricValidator
    clock: Clock
    journal: list[str]
    engine: CellRunMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run metric {code} not found")
        result = self.engine.compute(item)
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


def new_cell_run_metric_manager(store: CellRunMetricStore, clock: Clock, flags: Registry) -> CellRunMetricManager:
    return CellRunMetricManager(
        store=store,
        validator=default_cell_run_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_metric_engine(flags),
    )


def cell_run_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_cell_run_metric_code(code: str) -> str:
    """Puts a cell run metric code in its canonical CRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRM-"):
        return clean
    return f"CRM-{clean.replace(' ', '-')}"


def probe_cell_run_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_notebook_claims_for_metric(items: list[LenientNotebookClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_cell_run_metrics_from_claim(items: list[LenientNotebookClaim]) -> list[CellRunMetric]:
    out: list[CellRunMetric] = []
    for item in items:
        derived = new_cell_run_metric(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_cell_run_metric(item: CellRunMetric) -> str:
    return normalize_lenient_notebook_claim_code(item.code)
