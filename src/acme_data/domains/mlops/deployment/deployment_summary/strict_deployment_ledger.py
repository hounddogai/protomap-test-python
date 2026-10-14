"""Strict deployment ledgers: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.estimate.capped_feature_view_bundle import (
    CappedFeatureViewBundle,
    normalize_capped_feature_view_bundle_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictDeploymentLedgerStatus(StrEnum):
    """Where a strict deployment ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictDeploymentLedger:
    """A strict deployment ledger. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    schema_version: int
    row_count: int
    ratio: float
    status: StrictDeploymentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeploymentLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictDeploymentLedgerStatus) -> bool:
        match self.status:
            case StrictDeploymentLedgerStatus.CREATED:
                return next_ == StrictDeploymentLedgerStatus.VALIDATED or next_ == StrictDeploymentLedgerStatus.RETIRED
            case StrictDeploymentLedgerStatus.VALIDATED:
                return next_ == StrictDeploymentLedgerStatus.RETIRED
            case StrictDeploymentLedgerStatus.PUBLISHED:
                return next_ == StrictDeploymentLedgerStatus.RETIRED
        return False

    def move_to(self, next_: StrictDeploymentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict deployment ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'strict deployment ledger'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) * self.threshold, 2)

    def copy(self) -> StrictDeploymentLedger:
        return StrictDeploymentLedger(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            schema_version=self.schema_version,
            row_count=self.row_count,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_deployment_ledger(code: str, title: str) -> StrictDeploymentLedger:
    """Starts a strict deployment ledger in status created."""
    return StrictDeploymentLedger(
        code=code,
        title=title,
        threshold=0.0,
        schema_version=0,
        row_count=0,
        ratio=0.0,
        status=StrictDeploymentLedgerStatus.CREATED,
    )


class StrictDeploymentLedgerRule(Protocol):
    """A rule a strict deployment ledger must pass. Check returns its problems, or none."""

    def check(self, item: StrictDeploymentLedger) -> list[str]: ...


@dataclass
class StrictDeploymentLedgerCodePrefixRule:
    prefix: str

    def check(self, item: StrictDeploymentLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDeploymentLedgerRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictDeploymentLedger) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class StrictDeploymentLedgerThresholdRangeRule:
    min: float
    max: float

    def check(self, item: StrictDeploymentLedger) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictDeploymentLedgerRequiredCodeRule:
    message: str

    def check(self, item: StrictDeploymentLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeploymentLedgerCodeLengthRule:
    max_length: int

    def check(self, item: StrictDeploymentLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeploymentLedgerValidator:
    """Runs every rule of a strict deployment ledger."""

    rules: list[StrictDeploymentLedgerRule]

    def validate(self, item: StrictDeploymentLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictDeploymentLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDeploymentLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_deployment_ledger_validator() -> StrictDeploymentLedgerValidator:
    return StrictDeploymentLedgerValidator(
        rules=[StrictDeploymentLedgerCodePrefixRule(prefix="OPS"), StrictDeploymentLedgerRatioRangeRule(min=2.0, max=316.7), StrictDeploymentLedgerThresholdRangeRule(min=8.1, max=1763.2), StrictDeploymentLedgerRequiredCodeRule(message="strict deployment ledger needs an entry"), StrictDeploymentLedgerCodeLengthRule(max_length=1000)],
    )


class StrictDeploymentLedgerStore(Protocol):
    """Keeps strict deployment ledgers by code."""

    def find(self, code: str) -> StrictDeploymentLedger | None: ...

    def save(self, item: StrictDeploymentLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDeploymentLedger]: ...


@dataclass
class MemoryStrictDeploymentLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDeploymentLedger]
    order: list[str]

    def find(self, code: str) -> StrictDeploymentLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDeploymentLedger) -> None:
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

    def list(self) -> list[StrictDeploymentLedger]:
        out: list[StrictDeploymentLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_deployment_ledger_store() -> StrictDeploymentLedgerStore:
    return MemoryStrictDeploymentLedgerStore(items={}, order=[])


@dataclass
class CachedStrictDeploymentLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDeploymentLedgerStore
    entries: dict[str, StrictDeploymentLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDeploymentLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDeploymentLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDeploymentLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDeploymentLedger]:
        return self.inner.list()


def new_cached_strict_deployment_ledger_store(
    inner: MemoryStrictDeploymentLedgerStore,
    ttl: int,
    clock: Clock,
) -> StrictDeploymentLedgerStore:
    return CachedStrictDeploymentLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDeploymentLedgerQuery:
    """Selects strict deployment ledgers. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDeploymentLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDeploymentLedger]) -> list[StrictDeploymentLedger]:
        matched: list[StrictDeploymentLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_deployment_ledgers(
    store: StrictDeploymentLedgerStore,
    query: StrictDeploymentLedgerQuery,
) -> list[StrictDeploymentLedger]:
    return query.apply(store.list())


class StrictDeploymentLedgerStep(Protocol):
    """One step of the strict deployment ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDeploymentLedger, value: float) -> float: ...


@dataclass
class StrictDeploymentLedgerRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: StrictDeploymentLedger, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class PercentStrictDeploymentLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictDeploymentLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictDeploymentLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictDeploymentLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictDeploymentLedgerEngine:
    """Runs the strict deployment ledger steps in order and keeps a trace of each."""

    steps: list[StrictDeploymentLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictDeploymentLedger) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[StrictDeploymentLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_deployment_ledger_engine() -> StrictDeploymentLedgerEngine:
    return StrictDeploymentLedgerEngine(
        steps=[StrictDeploymentLedgerRatioOffsetAdjuster(weight=1.66), PercentStrictDeploymentLedgerAdjuster(percent=-8.5), TieredStrictDeploymentLedgerAdjuster(bounds=[3077.0, 5756.0, 6480.0, 9037.0], rates=[1.04, 1.05, 1.18, 0.92])],
        trace=[],
        floor=1.0,
        ceiling=10050.7,
    )


@dataclass
class StrictDeploymentLedgerView:
    """How screens and exports show a strict deployment ledger."""

    code: str
    title: str
    threshold_text: str
    schema_version_text: str
    row_count: str
    ratio: str
    status_label: str


def to_strict_deployment_ledger_view(item: StrictDeploymentLedger) -> StrictDeploymentLedgerView:
    return StrictDeploymentLedgerView(
        code=item.code,
        title=item.title,
        threshold_text=format(item.threshold, ".2f"),
        schema_version_text=str(item.schema_version),
        row_count=str(item.row_count),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_deployment_ledger_views(items: list[StrictDeploymentLedger]) -> list[StrictDeploymentLedgerView]:
    views: list[StrictDeploymentLedgerView] = []
    for item in items:
        views.append(to_strict_deployment_ledger_view(item))
    return views


def sum_strict_deployment_ledger_view(view: StrictDeploymentLedgerView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_schema_version = int(view.schema_version_text)
    parsed_row_count = int(view.row_count)
    return parsed_threshold + float(parsed_schema_version) + float(parsed_row_count)


@dataclass
class StrictDeploymentLedgerReport:
    """Totals of strict deployment ledgers by title."""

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


def build_strict_deployment_ledger_report(
    title: str,
    items: list[StrictDeploymentLedger],
    clock: Clock,
) -> StrictDeploymentLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictDeploymentLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictDeploymentLedgerWorkflow:
    """Moves strict deployment ledgers through their life cycle and keeps a journal of what it did."""

    store: StrictDeploymentLedgerStore
    validator: StrictDeploymentLedgerValidator
    clock: Clock
    journal: list[str]
    engine: StrictDeploymentLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict deployment ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictDeploymentLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict deployment ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictDeploymentLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict deployment ledger {code} not found")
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


def new_strict_deployment_ledger_workflow(
    store: StrictDeploymentLedgerStore,
    clock: Clock,
) -> StrictDeploymentLedgerWorkflow:
    return StrictDeploymentLedgerWorkflow(
        store=store,
        validator=default_strict_deployment_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_deployment_ledger_engine(),
    )


def classify_strict_deployment_ledger(score: float) -> str:
    """Names the band a strict deployment ledger score falls in."""
    if score < 10.3:
        return "critical"
    if score < 15.2:
        return "elevated"
    if score < 31.0:
        return "medium"
    if score < 82.7:
        return "watch"
    return "high"


def strict_deployment_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_deployment_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def strict_deployment_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_capped_feature_view_bundles_for_ledger(items: list[CappedFeatureViewBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_strict_deployment_ledgers_from_bundle(
    items: list[CappedFeatureViewBundle],
) -> list[StrictDeploymentLedger]:
    out: list[StrictDeploymentLedger] = []
    for item in items:
        derived = new_strict_deployment_ledger(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_strict_deployment_ledger(item: StrictDeploymentLedger) -> str:
    return normalize_capped_feature_view_bundle_code(item.code)
