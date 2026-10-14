"""Variant schedules: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_digest.primary_analysis_agreement import (
    PrimaryAnalysisAgreement,
    primary_analysis_agreement_bucket,
)
from acme_data.domains.experimentation.variant.metric.pending_variant_claim import PendingVariantClaim
from acme_data.domains.experimentation.variant.metric.variant_metric import normalize_variant_metric_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class VariantScheduleStatus(StrEnum):
    """Where a variant schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class VariantSchedule:
    """One variant schedule, with what the planners need to act on it."""

    code: str
    label: str
    country: str
    contact_email: str
    unit: str
    quantity: int
    phone: str
    timezone: str
    segment: str
    status: VariantScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: VariantScheduleStatus) -> bool:
        match self.status:
            case VariantScheduleStatus.PLANNED:
                return next_ == VariantScheduleStatus.COMPLETED
            case VariantScheduleStatus.SCHEDULED:
                match next_:
                    case VariantScheduleStatus.COMPLETED:
                        return True
                return False
            case VariantScheduleStatus.IN_PROGRESS:
                return next_ == VariantScheduleStatus.COMPLETED or next_ == VariantScheduleStatus.CANCELLED
            case VariantScheduleStatus.COMPLETED:
                return next_ == VariantScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: VariantScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> VariantSchedule:
        return VariantSchedule(
            code=self.code,
            label=self.label,
            country=self.country,
            contact_email=self.contact_email,
            unit=self.unit,
            quantity=self.quantity,
            phone=self.phone,
            timezone=self.timezone,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_variant_schedule(code: str, label: str) -> VariantSchedule:
    """Starts a variant schedule in status planned."""
    return VariantSchedule(
        code=code,
        label=label,
        country="",
        contact_email="",
        unit="",
        quantity=0,
        phone="",
        timezone="",
        segment="",
        status=VariantScheduleStatus.PLANNED,
    )


class VariantScheduleRule(Protocol):
    """A rule a variant schedule must pass. Check returns its problems, or none."""

    def check(self, item: VariantSchedule) -> list[str]: ...


@dataclass
class VariantScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: VariantSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class VariantScheduleCodeLengthRule:
    max_length: int

    def check(self, item: VariantSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantScheduleRequiredCodeRule:
    message: str

    def check(self, item: VariantSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantScheduleRequiredLabelRule:
    message: str

    def check(self, item: VariantSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantScheduleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: VariantSchedule) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class VariantScheduleValidator:
    """Runs every rule of a variant schedule."""

    rules: list[VariantScheduleRule]

    def validate(self, item: VariantSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_schedule_validator() -> VariantScheduleValidator:
    return VariantScheduleValidator(
        rules=[VariantScheduleAllowedCodeRule(allowed=["capped"]), VariantScheduleCodeLengthRule(max_length=120), VariantScheduleRequiredCodeRule(message="variant schedule needs this field"), VariantScheduleRequiredLabelRule(message="variant schedule needs this field"), VariantScheduleQuantityRangeRule(min=120, max=86400)],
    )


class VariantScheduleStore(Protocol):
    """Keeps variant schedules by code."""

    def find(self, code: str) -> VariantSchedule | None: ...

    def save(self, item: VariantSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantSchedule]: ...


@dataclass
class MemoryVariantScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantSchedule]
    order: list[str]

    def find(self, code: str) -> VariantSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantSchedule) -> None:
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

    def list(self) -> list[VariantSchedule]:
        out: list[VariantSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_schedule_store() -> VariantScheduleStore:
    return MemoryVariantScheduleStore(items={}, order=[])


@dataclass
class CachedVariantScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantScheduleStore
    entries: dict[str, VariantSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantSchedule]:
        return self.inner.list()


def new_cached_variant_schedule_store(
    inner: MemoryVariantScheduleStore,
    ttl: int,
    clock: Clock,
) -> VariantScheduleStore:
    return CachedVariantScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantScheduleQuery:
    """Selects variant schedules. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantSchedule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantSchedule]) -> list[VariantSchedule]:
        matched: list[VariantSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_schedules(store: VariantScheduleStore, query: VariantScheduleQuery) -> list[VariantSchedule]:
    return query.apply(store.list())


class VariantScheduleFactor(Protocol):
    """One step of the variant schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantSchedule, value: float) -> float: ...


@dataclass
class PercentVariantScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryVariantScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: VariantSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingVariantScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class VariantScheduleEngine:
    """Runs the variant schedule steps in order and keeps a trace of each."""

    steps: list[VariantScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: VariantSchedule) -> float:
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

    def evaluate_all(self, items: list[VariantSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_variant_schedule_engine() -> VariantScheduleEngine:
    return VariantScheduleEngine(
        steps=[PercentVariantScheduleAdjuster(percent=1.6), CountryVariantScheduleAdjuster(factors={"south": 1.27, "retail": 1.01, "central": 1.03}), RoundingVariantScheduleAdjuster(step=5.0)],
        trace=[],
        floor=3.5,
        ceiling=88863.2,
    )


@dataclass
class VariantScheduleView:
    """How screens and exports show a variant schedule."""

    code: str
    label: str
    country: str
    contact_email: str
    unit: str
    quantity: str
    phone: str
    timezone: str
    segment_text: str
    status_label: str


def to_variant_schedule_view(item: VariantSchedule) -> VariantScheduleView:
    return VariantScheduleView(
        code=truncate(item.code, 64),
        label=item.label,
        country=truncate(item.country, 80),
        contact_email=item.contact_email,
        unit=truncate(item.unit, 40),
        quantity=str(item.quantity),
        phone=truncate(item.phone, 120),
        timezone=truncate(item.timezone, 80),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_variant_schedule_views(items: list[VariantSchedule]) -> list[VariantScheduleView]:
    views: list[VariantScheduleView] = []
    for item in items:
        views.append(to_variant_schedule_view(item))
    return views


def sum_variant_schedule_view(view: VariantScheduleView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class VariantScheduleReport:
    """Totals of variant schedules by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_variant_schedule_report(title: str, items: list[VariantSchedule], clock: Clock) -> VariantScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return VariantScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class VariantScheduleDesk:
    """Moves variant schedules through their life cycle and keeps a journal of what it did."""

    store: VariantScheduleStore
    validator: VariantScheduleValidator
    clock: Clock
    journal: list[str]
    engine: VariantScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant schedule {code} not found")
        result = self.engine.evaluate(item)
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


def new_variant_schedule_desk(store: VariantScheduleStore, clock: Clock) -> VariantScheduleDesk:
    return VariantScheduleDesk(
        store=store,
        validator=default_variant_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_schedule_engine(),
    )


def normalize_variant_schedule_code(code: str) -> str:
    """Puts a variant schedule code in its canonical VS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VS-"):
        return clean
    return f"VS-{clean.replace(' ', '-')}"


def variant_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def variant_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75350.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75350.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_variant_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_variant_claims_for_schedule(items: list[PendingVariantClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_variant_schedules_from_claim(items: list[PendingVariantClaim]) -> list[VariantSchedule]:
    out: list[VariantSchedule] = []
    for item in items:
        derived = new_variant_schedule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_variant_schedule(item: VariantSchedule) -> str:
    return normalize_variant_metric_code(item.code)


def summarize_primary_analysis_agreements_for_schedule(items: list[PrimaryAnalysisAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_variant_schedules_from_agreement(items: list[PrimaryAnalysisAgreement]) -> list[VariantSchedule]:
    out: list[VariantSchedule] = []
    for item in items:
        derived = new_variant_schedule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_variant_schedule(item: VariantSchedule) -> str:
    return primary_analysis_agreement_bucket(item.measured_value())
