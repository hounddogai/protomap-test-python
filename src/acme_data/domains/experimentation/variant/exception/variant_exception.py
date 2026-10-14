"""Variant exceptions: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class VariantExceptionStatus(StrEnum):
    """Where a variant exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class VariantException:
    """A variant exception as the variant team keeps it."""

    code: str
    label: str
    reviewer: str
    visible: bool
    currency: str
    job_id: str
    watermark: int
    sequence: int
    dataset_id: str
    floor_value: float
    duration_minutes: int
    status: VariantExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: VariantExceptionStatus) -> bool:
        match self.status:
            case VariantExceptionStatus.PLANNED:
                match next_:
                    case VariantExceptionStatus.COMPLETED | VariantExceptionStatus.CANCELLED:
                        return True
                return False
            case VariantExceptionStatus.SCHEDULED:
                match next_:
                    case VariantExceptionStatus.IN_PROGRESS:
                        return True
                return False
            case VariantExceptionStatus.IN_PROGRESS:
                return next_ == VariantExceptionStatus.COMPLETED
            case VariantExceptionStatus.COMPLETED:
                match next_:
                    case VariantExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.watermark) + float(self.duration_minutes), 2)

    def copy(self) -> VariantException:
        return VariantException(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            visible=self.visible,
            currency=self.currency,
            job_id=self.job_id,
            watermark=self.watermark,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_exception(code: str, label: str) -> VariantException:
    """Starts a variant exception in status planned."""
    return VariantException(
        code=code,
        label=label,
        reviewer="",
        visible=False,
        currency="",
        job_id="",
        watermark=0,
        sequence=0,
        dataset_id="",
        floor_value=0.0,
        duration_minutes=0,
        status=VariantExceptionStatus.PLANNED,
    )


class VariantExceptionRule(Protocol):
    """A rule a variant exception must pass. Check returns its problems, or none."""

    def check(self, item: VariantException) -> list[str]: ...


@dataclass
class VariantExceptionFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: VariantException) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantExceptionAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: VariantException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is too long"]
        return []


@dataclass
class VariantExceptionRequiredCurrencyRule:
    message: str

    def check(self, item: VariantException) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantExceptionDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: VariantException) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantExceptionReviewerLengthRule:
    max_length: int

    def check(self, item: VariantException) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantExceptionValidator:
    """Runs every rule of a variant exception."""

    rules: list[VariantExceptionRule]

    def validate(self, item: VariantException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_exception_validator() -> VariantExceptionValidator:
    return VariantExceptionValidator(
        rules=[VariantExceptionFloorValueRangeRule(min=0.6, max=2918.6), VariantExceptionAllowedReviewerRule(allowed=["fallback"]), VariantExceptionRequiredCurrencyRule(message="variant exception needs a value"), VariantExceptionDurationMinutesRangeRule(min=64, max=86400), VariantExceptionReviewerLengthRule(max_length=86400)],
    )


class VariantExceptionStore(Protocol):
    """Keeps variant exceptions by code."""

    def find(self, code: str) -> VariantException | None: ...

    def save(self, item: VariantException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantException]: ...


@dataclass
class MemoryVariantExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantException]
    order: list[str]

    def find(self, code: str) -> VariantException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantException) -> None:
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

    def list(self) -> list[VariantException]:
        out: list[VariantException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_exception_store() -> VariantExceptionStore:
    return MemoryVariantExceptionStore(items={}, order=[])


@dataclass
class CachedVariantExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantExceptionStore
    entries: dict[str, VariantException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantException]:
        return self.inner.list()


def new_cached_variant_exception_store(
    inner: MemoryVariantExceptionStore,
    ttl: int,
    clock: Clock,
) -> VariantExceptionStore:
    return CachedVariantExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantExceptionQuery:
    """Selects variant exceptions. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantException]) -> list[VariantException]:
        matched: list[VariantException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_exceptions(store: VariantExceptionStore, query: VariantExceptionQuery) -> list[VariantException]:
    return query.apply(store.list())


class VariantExceptionStep(Protocol):
    """One step of the variant exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantException, value: float) -> float: ...


@dataclass
class TieredVariantExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingVariantExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class VariantExceptionFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: VariantException, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapVariantExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedVariantExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantExceptionEngine:
    """Runs the variant exception steps in order and keeps a trace of each."""

    steps: list[VariantExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: VariantException) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_variant_exception_engine(flags: Registry) -> VariantExceptionEngine:
    return VariantExceptionEngine(
        steps=[TieredVariantExceptionAdjuster(bounds=[671.0, 7984.0], rates=[0.9, 1.1]), RoundingVariantExceptionAdjuster(step=1.0), VariantExceptionFloorValueOffsetAdjuster(weight=1.67), CapVariantExceptionAdjuster(cap=4488.0), FlaggedVariantExceptionAdjuster(flags=flags, flag="variant-exception-default", percent=-7.2)],
        trace=[],
        floor=1.3,
        ceiling=81143.0,
    )


@dataclass
class VariantExceptionView:
    """How screens and exports show a variant exception."""

    code_text: str
    label: str
    reviewer_text: str
    visible: str
    currency: str
    job_id_text: str
    watermark: str
    sequence: str
    dataset_id: str
    floor_value_text: str
    duration_minutes: str
    status_label: str


def to_variant_exception_view(item: VariantException) -> VariantExceptionView:
    return VariantExceptionView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 80),
        reviewer_text=truncate(item.reviewer, 80),
        visible=f"{item.visible}",
        currency=truncate(item.currency, 40),
        job_id_text=truncate(item.job_id, 120),
        watermark=str(item.watermark),
        sequence=str(item.sequence),
        dataset_id=item.dataset_id,
        floor_value_text=format(item.floor_value, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_variant_exception_views(items: list[VariantException]) -> list[VariantExceptionView]:
    views: list[VariantExceptionView] = []
    for item in items:
        views.append(to_variant_exception_view(item))
    return views


def sum_variant_exception_view(view: VariantExceptionView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_sequence = int(view.sequence)
    parsed_floor_value = float(view.floor_value_text)
    return float(parsed_watermark) + float(parsed_sequence) + parsed_floor_value


@dataclass
class VariantExceptionReport:
    """Totals of variant exceptions by label."""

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


def build_variant_exception_report(
    title: str,
    items: list[VariantException],
    clock: Clock,
) -> VariantExceptionReport:
    groups: dict[str, list[VariantException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[VariantException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return VariantExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class VariantExceptionWorkflow:
    """Moves variant exceptions through their life cycle and keeps a journal of what it did."""

    store: VariantExceptionStore
    validator: VariantExceptionValidator
    clock: Clock
    journal: list[str]
    engine: VariantExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant exception {code} not found")
        result = self.engine.price(item)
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


def new_variant_exception_workflow(
    store: VariantExceptionStore,
    clock: Clock,
    flags: Registry,
) -> VariantExceptionWorkflow:
    return VariantExceptionWorkflow(
        store=store,
        validator=default_variant_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_exception_engine(flags),
    )


def normalize_variant_exception_code(code: str) -> str:
    """Puts a variant exception code in its canonical VE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VE-"):
        return clean
    return f"VE-{clean.replace(' ', '-')}"


def variant_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def variant_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
