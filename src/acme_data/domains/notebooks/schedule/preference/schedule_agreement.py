"""Schedule agreements: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_mapping.export_batch import ExportBatch
from acme_data.domains.notebooks.export_item.export_mapping.lenient_export_mapping import (
    lenient_export_mapping_bucket,
)
from acme_data.domains.notebooks.notebook.notebook_ledger.tiered_notebook_forecast import (
    TieredNotebookForecast,
    normalize_tiered_notebook_forecast_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduleAgreementStatus(StrEnum):
    """Where a schedule agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduleAgreement:
    """A schedule agreement as the schedule team keeps it."""

    code: str
    title: str
    pinned: bool
    minimum: float
    window_days: int
    dataset_id: str
    drift: float
    threshold: float
    currency: str
    status: ScheduleAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduleAgreementStatus) -> bool:
        match self.status:
            case ScheduleAgreementStatus.PROPOSED:
                match next_:
                    case ScheduleAgreementStatus.REJECTED:
                        return True
                return False
            case ScheduleAgreementStatus.APPROVED:
                return next_ == ScheduleAgreementStatus.WITHDRAWN
            case ScheduleAgreementStatus.REJECTED:
                return next_ == ScheduleAgreementStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduleAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schedule agreement'} {self.code}"

    def projected_value(self) -> float:
        return round(self.drift + self.minimum, 2)

    def copy(self) -> ScheduleAgreement:
        return ScheduleAgreement(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            minimum=self.minimum,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            drift=self.drift,
            threshold=self.threshold,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schedule_agreement(code: str, title: str) -> ScheduleAgreement:
    """Starts a schedule agreement in status proposed."""
    return ScheduleAgreement(
        code=code,
        title=title,
        pinned=False,
        minimum=0.0,
        window_days=0,
        dataset_id="",
        drift=0.0,
        threshold=0.0,
        currency="",
        status=ScheduleAgreementStatus.PROPOSED,
    )


class ScheduleAgreementRule(Protocol):
    """A rule a schedule agreement must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleAgreement) -> list[str]: ...


@dataclass
class ScheduleAgreementRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduleAgreement) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleAgreementDatasetIdLengthRule:
    max_length: int

    def check(self, item: ScheduleAgreement) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleAgreementMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleAgreement) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleAgreementTitleLengthRule:
    max_length: int

    def check(self, item: ScheduleAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleAgreementValidator:
    """Runs every rule of a schedule agreement."""

    rules: list[ScheduleAgreementRule]

    def validate(self, item: ScheduleAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_agreement_validator() -> ScheduleAgreementValidator:
    return ScheduleAgreementValidator(
        rules=[ScheduleAgreementRequiredDatasetIdRule(message="schedule agreement needs an entry"), ScheduleAgreementDatasetIdLengthRule(max_length=3600), ScheduleAgreementMinimumRangeRule(min=5.8, max=1915.2), ScheduleAgreementTitleLengthRule(max_length=86400)],
    )


class ScheduleAgreementStore(Protocol):
    """Keeps schedule agreements by code."""

    def find(self, code: str) -> ScheduleAgreement | None: ...

    def save(self, item: ScheduleAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleAgreement]: ...


@dataclass
class MemoryScheduleAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleAgreement]
    order: list[str]

    def find(self, code: str) -> ScheduleAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleAgreement) -> None:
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

    def list(self) -> list[ScheduleAgreement]:
        out: list[ScheduleAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_agreement_store() -> ScheduleAgreementStore:
    return MemoryScheduleAgreementStore(items={}, order=[])


@dataclass
class CachedScheduleAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleAgreementStore
    entries: dict[str, ScheduleAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleAgreement]:
        return self.inner.list()


def new_cached_schedule_agreement_store(
    inner: MemoryScheduleAgreementStore,
    ttl: int,
    clock: Clock,
) -> ScheduleAgreementStore:
    return CachedScheduleAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleAgreementQuery:
    """Selects schedule agreements. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleAgreement]) -> list[ScheduleAgreement]:
        matched: list[ScheduleAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_agreements(
    store: ScheduleAgreementStore,
    query: ScheduleAgreementQuery,
) -> list[ScheduleAgreement]:
    return query.apply(store.list())


class ScheduleAgreementStep(Protocol):
    """One step of the schedule agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleAgreement, value: float) -> float: ...


@dataclass
class TieredScheduleAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduleAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduleAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduleAgreementEngine:
    """Runs the schedule agreement steps in order and keeps a trace of each."""

    steps: list[ScheduleAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduleAgreement) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schedule_agreement_engine() -> ScheduleAgreementEngine:
    return ScheduleAgreementEngine(
        steps=[TieredScheduleAgreementAdjuster(bounds=[2973.0, 4586.0], rates=[1.15, 0.88]), PercentScheduleAgreementAdjuster(percent=14.6), MinimumScheduleAgreementAdjuster(minimum=24.8)],
        trace=[],
        floor=2.5,
        ceiling=39455.3,
    )


@dataclass
class ScheduleAgreementView:
    """How screens and exports show a schedule agreement."""

    code: str
    title: str
    pinned_text: str
    minimum: str
    window_days: str
    dataset_id: str
    drift_text: str
    threshold_text: str
    currency: str
    status_label: str


def to_schedule_agreement_view(item: ScheduleAgreement) -> ScheduleAgreementView:
    return ScheduleAgreementView(
        code=item.code,
        title=truncate(item.title, 64),
        pinned_text=f"{item.pinned}",
        minimum=format(item.minimum, ".2f"),
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        drift_text=format(item.drift, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_schedule_agreement_views(items: list[ScheduleAgreement]) -> list[ScheduleAgreementView]:
    views: list[ScheduleAgreementView] = []
    for item in items:
        views.append(to_schedule_agreement_view(item))
    return views


def sum_schedule_agreement_view(view: ScheduleAgreementView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift_text)
    return parsed_minimum + float(parsed_window_days) + parsed_drift


@dataclass
class ScheduleAgreementReport:
    """Totals of schedule agreements by title."""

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


def build_schedule_agreement_report(
    title: str,
    items: list[ScheduleAgreement],
    clock: Clock,
) -> ScheduleAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduleAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleAgreementWorkflow:
    """Moves schedule agreements through their life cycle and keeps a journal of what it did."""

    store: ScheduleAgreementStore
    validator: ScheduleAgreementValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleAgreementStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleAgreementStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule agreement {code} not found")
        result = self.engine.evaluate(item)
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


def new_schedule_agreement_workflow(store: ScheduleAgreementStore, clock: Clock) -> ScheduleAgreementWorkflow:
    return ScheduleAgreementWorkflow(
        store=store,
        validator=default_schedule_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_agreement_engine(),
    )


def schedule_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_schedule_agreement_code(code: str) -> str:
    """Puts a schedule agreement code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"


def merge_schedule_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schedule_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87077.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87077.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_notebook_forecasts_for_agreement(items: list[TieredNotebookForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_schedule_agreements_from_forecast(items: list[TieredNotebookForecast]) -> list[ScheduleAgreement]:
    out: list[ScheduleAgreement] = []
    for item in items:
        derived = new_schedule_agreement(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_schedule_agreement(item: ScheduleAgreement) -> str:
    return normalize_tiered_notebook_forecast_code(item.code)


def summarize_export_batches_for_agreement(items: list[ExportBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_schedule_agreements_from_batch(items: list[ExportBatch]) -> list[ScheduleAgreement]:
    out: list[ScheduleAgreement] = []
    for item in items:
        derived = new_schedule_agreement(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_schedule_agreement(item: ScheduleAgreement) -> str:
    return lenient_export_mapping_bucket(item.projected_value())
