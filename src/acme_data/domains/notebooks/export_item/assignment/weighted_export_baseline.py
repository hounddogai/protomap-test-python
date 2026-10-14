"""Weighted export baselines: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.agreement.notebook_agreement import (
    NotebookAgreement,
    notebook_agreement_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedExportBaselineStatus(StrEnum):
    """Where a weighted export baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedExportBaseline:
    """One weighted export baseline, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    category: str
    model_id: str
    bytes_scanned: int
    status: WeightedExportBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExportBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedExportBaselineStatus) -> bool:
        match self.status:
            case WeightedExportBaselineStatus.REQUESTED:
                match next_:
                    case WeightedExportBaselineStatus.EXPIRED:
                        return True
                return False
            case WeightedExportBaselineStatus.GRANTED:
                return next_ == WeightedExportBaselineStatus.REVOKED or next_ == WeightedExportBaselineStatus.EXPIRED
            case WeightedExportBaselineStatus.REVOKED:
                return next_ == WeightedExportBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedExportBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted export baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> WeightedExportBaseline:
        return WeightedExportBaseline(
            code=self.code,
            label=self.label,
            title=self.title,
            category=self.category,
            model_id=self.model_id,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_export_baseline(code: str, label: str) -> WeightedExportBaseline:
    """Starts a weighted export baseline in status requested."""
    return WeightedExportBaseline(
        code=code,
        label=label,
        title="",
        category="",
        model_id="",
        bytes_scanned=0,
        status=WeightedExportBaselineStatus.REQUESTED,
    )


class WeightedExportBaselineRule(Protocol):
    """A rule a weighted export baseline must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExportBaseline) -> list[str]: ...


@dataclass
class WeightedExportBaselineCodeLengthRule:
    max_length: int

    def check(self, item: WeightedExportBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExportBaselineRequiredCodeRule:
    message: str

    def check(self, item: WeightedExportBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExportBaselineCodePrefixRule:
    prefix: str

    def check(self, item: WeightedExportBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedExportBaselineValidator:
    """Runs every rule of a weighted export baseline."""

    rules: list[WeightedExportBaselineRule]

    def validate(self, item: WeightedExportBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExportBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExportBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_export_baseline_validator() -> WeightedExportBaselineValidator:
    return WeightedExportBaselineValidator(
        rules=[WeightedExportBaselineCodeLengthRule(max_length=255), WeightedExportBaselineRequiredCodeRule(message="weighted export baseline needs an entry"), WeightedExportBaselineCodePrefixRule(prefix="ACM")],
    )


class WeightedExportBaselineStore(Protocol):
    """Keeps weighted export baselines by code."""

    def find(self, code: str) -> WeightedExportBaseline | None: ...

    def save(self, item: WeightedExportBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExportBaseline]: ...


@dataclass
class MemoryWeightedExportBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExportBaseline]
    order: list[str]

    def find(self, code: str) -> WeightedExportBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExportBaseline) -> None:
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

    def list(self) -> list[WeightedExportBaseline]:
        out: list[WeightedExportBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_export_baseline_store() -> WeightedExportBaselineStore:
    return MemoryWeightedExportBaselineStore(items={}, order=[])


@dataclass
class CachedWeightedExportBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExportBaselineStore
    entries: dict[str, WeightedExportBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExportBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExportBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExportBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExportBaseline]:
        return self.inner.list()


def new_cached_weighted_export_baseline_store(
    inner: MemoryWeightedExportBaselineStore,
    ttl: int,
    clock: Clock,
) -> WeightedExportBaselineStore:
    return CachedWeightedExportBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExportBaselineQuery:
    """Selects weighted export baselines. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExportBaseline) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExportBaseline]) -> list[WeightedExportBaseline]:
        matched: list[WeightedExportBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_export_baselines(
    store: WeightedExportBaselineStore,
    query: WeightedExportBaselineQuery,
) -> list[WeightedExportBaseline]:
    return query.apply(store.list())


class WeightedExportBaselineModifier(Protocol):
    """One step of the weighted export baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExportBaseline, value: float) -> float: ...


@dataclass
class CategoryWeightedExportBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: WeightedExportBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedExportBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExportBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedExportBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExportBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedExportBaselineBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: WeightedExportBaseline, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredWeightedExportBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedExportBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedExportBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedExportBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedExportBaselineEngine:
    """Runs the weighted export baseline steps in order and keeps a trace of each."""

    steps: list[WeightedExportBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedExportBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedExportBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_export_baseline_engine() -> WeightedExportBaselineEngine:
    return WeightedExportBaselineEngine(
        steps=[CategoryWeightedExportBaselineAdjuster(factors={"retail": 0.77, "north": 1.1}), PercentWeightedExportBaselineAdjuster(percent=-5.6), MinimumWeightedExportBaselineAdjuster(minimum=40.0), WeightedExportBaselineBytesScannedOffsetAdjuster(weight=1.19), TieredWeightedExportBaselineAdjuster(bounds=[648.0, 1098.0, 7007.0, 9631.0], rates=[0.85, 0.81, 0.9, 0.85]), RoundingWeightedExportBaselineAdjuster(step=5.0)],
        trace=[],
        floor=4.2,
        ceiling=14301.3,
    )


@dataclass
class WeightedExportBaselineView:
    """How screens and exports show a weighted export baseline."""

    code: str
    label: str
    title: str
    category_text: str
    model_id: str
    bytes_scanned_text: str
    status_label: str


def to_weighted_export_baseline_view(item: WeightedExportBaseline) -> WeightedExportBaselineView:
    return WeightedExportBaselineView(
        code=truncate(item.code, 120),
        label=item.label,
        title=item.title,
        category_text=item.category,
        model_id=truncate(item.model_id, 64),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_export_baseline_views(items: list[WeightedExportBaseline]) -> list[WeightedExportBaselineView]:
    views: list[WeightedExportBaselineView] = []
    for item in items:
        views.append(to_weighted_export_baseline_view(item))
    return views


def sum_weighted_export_baseline_view(view: WeightedExportBaselineView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_bytes_scanned)


@dataclass
class WeightedExportBaselineReport:
    """Totals of weighted export baselines by category."""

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


def build_weighted_export_baseline_report(
    title: str,
    items: list[WeightedExportBaseline],
    clock: Clock,
) -> WeightedExportBaselineReport:
    groups: dict[str, list[WeightedExportBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedExportBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return WeightedExportBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedExportBaselineDesk:
    """Moves weighted export baselines through their life cycle and keeps a journal of what it did."""

    store: WeightedExportBaselineStore
    validator: WeightedExportBaselineValidator
    clock: Clock
    journal: list[str]
    engine: WeightedExportBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedExportBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedExportBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export baseline {code} not found")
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


def new_weighted_export_baseline_desk(
    store: WeightedExportBaselineStore,
    clock: Clock,
) -> WeightedExportBaselineDesk:
    return WeightedExportBaselineDesk(
        store=store,
        validator=default_weighted_export_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_export_baseline_engine(),
    )


def weighted_export_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def weighted_export_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_export_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_notebook_agreements_for_baseline(items: list[NotebookAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_weighted_export_baselines_from_agreement(items: list[NotebookAgreement]) -> list[WeightedExportBaseline]:
    out: list[WeightedExportBaseline] = []
    for item in items:
        derived = new_weighted_export_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_weighted_export_baseline(item: WeightedExportBaseline) -> float:
    return notebook_agreement_weight(5, True)
