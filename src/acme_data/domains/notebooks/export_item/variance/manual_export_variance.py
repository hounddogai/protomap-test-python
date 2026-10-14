"""Manual export variances: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.cycle.global_parameter_agreement import global_parameter_agreement_weight
from acme_data.domains.notebooks.parameter.cycle.rolling_parameter_claim import RollingParameterClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualExportVarianceStatus(StrEnum):
    """Where a manual export variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualExportVariance:
    """A manual export variance. Its code is unique within a tenant."""

    code: str
    name: str
    attributes: dict[str, str]
    watermark: int
    dataset_id: str
    model_id: str
    external_ref: str
    status: ManualExportVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExportVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualExportVarianceStatus) -> bool:
        match self.status:
            case ManualExportVarianceStatus.PLANNED:
                return next_ == ManualExportVarianceStatus.IN_PROGRESS or next_ == ManualExportVarianceStatus.CANCELLED
            case ManualExportVarianceStatus.SCHEDULED:
                return next_ == ManualExportVarianceStatus.CANCELLED
            case ManualExportVarianceStatus.IN_PROGRESS:
                match next_:
                    case ManualExportVarianceStatus.CANCELLED:
                        return True
                return False
            case ManualExportVarianceStatus.COMPLETED:
                return next_ == ManualExportVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: ManualExportVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual export variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> ManualExportVariance:
        return ManualExportVariance(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            model_id=self.model_id,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_export_variance(code: str, name: str) -> ManualExportVariance:
    """Starts a manual export variance in status planned."""
    return ManualExportVariance(
        code=code,
        name=name,
        attributes={},
        watermark=0,
        dataset_id="",
        model_id="",
        external_ref="",
        status=ManualExportVarianceStatus.PLANNED,
    )


class ManualExportVarianceRule(Protocol):
    """A rule a manual export variance must pass. Check returns its problems, or none."""

    def check(self, item: ManualExportVariance) -> list[str]: ...


@dataclass
class ManualExportVarianceRequiredModelIdRule:
    message: str

    def check(self, item: ManualExportVariance) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExportVarianceModelIdLengthRule:
    max_length: int

    def check(self, item: ManualExportVariance) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExportVarianceRequiredCodeRule:
    message: str

    def check(self, item: ManualExportVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExportVarianceValidator:
    """Runs every rule of a manual export variance."""

    rules: list[ManualExportVarianceRule]

    def validate(self, item: ManualExportVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualExportVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExportVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_export_variance_validator() -> ManualExportVarianceValidator:
    return ManualExportVarianceValidator(
        rules=[ManualExportVarianceRequiredModelIdRule(message="manual export variance needs a value"), ManualExportVarianceModelIdLengthRule(max_length=64), ManualExportVarianceRequiredCodeRule(message="manual export variance needs a value")],
    )


class ManualExportVarianceStore(Protocol):
    """Keeps manual export variances by code."""

    def find(self, code: str) -> ManualExportVariance | None: ...

    def save(self, item: ManualExportVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExportVariance]: ...


@dataclass
class MemoryManualExportVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExportVariance]
    order: list[str]

    def find(self, code: str) -> ManualExportVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExportVariance) -> None:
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

    def list(self) -> list[ManualExportVariance]:
        out: list[ManualExportVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_export_variance_store() -> ManualExportVarianceStore:
    return MemoryManualExportVarianceStore(items={}, order=[])


@dataclass
class CachedManualExportVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExportVarianceStore
    entries: dict[str, ManualExportVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExportVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExportVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExportVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExportVariance]:
        return self.inner.list()


def new_cached_manual_export_variance_store(
    inner: MemoryManualExportVarianceStore,
    ttl: int,
    clock: Clock,
) -> ManualExportVarianceStore:
    return CachedManualExportVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExportVarianceQuery:
    """Selects manual export variances. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExportVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExportVariance]) -> list[ManualExportVariance]:
        matched: list[ManualExportVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_export_variances(
    store: ManualExportVarianceStore,
    query: ManualExportVarianceQuery,
) -> list[ManualExportVariance]:
    return query.apply(store.list())


class ManualExportVarianceStep(Protocol):
    """One step of the manual export variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExportVariance, value: float) -> float: ...


@dataclass
class MinimumManualExportVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualExportVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualExportVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualExportVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualExportVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualExportVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualExportVarianceEngine:
    """Runs the manual export variance steps in order and keeps a trace of each."""

    steps: list[ManualExportVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualExportVariance) -> float:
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

    def evaluate_all(self, items: list[ManualExportVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_export_variance_engine() -> ManualExportVarianceEngine:
    return ManualExportVarianceEngine(
        steps=[MinimumManualExportVarianceAdjuster(minimum=9.2), PercentManualExportVarianceAdjuster(percent=22.8), CapManualExportVarianceAdjuster(cap=37080.0)],
        trace=[],
        floor=3.3,
        ceiling=96500.8,
    )


@dataclass
class ManualExportVarianceReport:
    """Totals of manual export variances by name."""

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


def build_manual_export_variance_report(
    title: str,
    items: list[ManualExportVariance],
    clock: Clock,
) -> ManualExportVarianceReport:
    groups: dict[str, list[ManualExportVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualExportVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualExportVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_export_variance_code(code: str) -> str:
    """Puts a manual export variance code in its canonical MEV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MEV-"):
        return clean
    return f"MEV-{clean.replace(' ', '-')}"


def manual_export_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61152.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61152.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_export_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_rolling_parameter_claims_for_variance(items: list[RollingParameterClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_export_variances_from_claim(items: list[RollingParameterClaim]) -> list[ManualExportVariance]:
    out: list[ManualExportVariance] = []
    for item in items:
        derived = new_manual_export_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_manual_export_variance(item: ManualExportVariance) -> float:
    return global_parameter_agreement_weight(2, True)
