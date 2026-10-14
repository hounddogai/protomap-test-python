"""Audit reservations: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.targets.manual_purpose_tier import normalize_manual_purpose_tier_code
from acme_data.domains.governance.purpose.targets.primary_purpose_target import PrimaryPurposeTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AuditReservationStatus(StrEnum):
    """Where a audit reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AuditReservation:
    """A audit reservation as the audit team keeps it."""

    code: str
    label: str
    name: str
    currency: str
    margin: float
    active: bool
    reviewer: str
    weight: float
    status: AuditReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AuditReservationStatus) -> bool:
        match self.status:
            case AuditReservationStatus.CREATED:
                match next_:
                    case AuditReservationStatus.RETIRED:
                        return True
                return False
            case AuditReservationStatus.VALIDATED:
                match next_:
                    case AuditReservationStatus.PUBLISHED | AuditReservationStatus.RETIRED:
                        return True
                return False
            case AuditReservationStatus.PUBLISHED:
                return next_ == AuditReservationStatus.RETIRED
        return False

    def move_to(self, next_: AuditReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(self.weight + self.margin, 2)

    def copy(self) -> AuditReservation:
        return AuditReservation(
            code=self.code,
            label=self.label,
            name=self.name,
            currency=self.currency,
            margin=self.margin,
            active=self.active,
            reviewer=self.reviewer,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_audit_reservation(code: str, label: str) -> AuditReservation:
    """Starts a audit reservation in status created."""
    return AuditReservation(
        code=code,
        label=label,
        name="",
        currency="",
        margin=0.0,
        active=False,
        reviewer="",
        weight=0.0,
        status=AuditReservationStatus.CREATED,
    )


class AuditReservationStore(Protocol):
    """Keeps audit reservations by code."""

    def find(self, code: str) -> AuditReservation | None: ...

    def save(self, item: AuditReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditReservation]: ...


@dataclass
class MemoryAuditReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditReservation]
    order: list[str]

    def find(self, code: str) -> AuditReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditReservation) -> None:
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

    def list(self) -> list[AuditReservation]:
        out: list[AuditReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_reservation_store() -> AuditReservationStore:
    return MemoryAuditReservationStore(items={}, order=[])


@dataclass
class CachedAuditReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditReservationStore
    entries: dict[str, AuditReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditReservation]:
        return self.inner.list()


def new_cached_audit_reservation_store(
    inner: MemoryAuditReservationStore,
    ttl: int,
    clock: Clock,
) -> AuditReservationStore:
    return CachedAuditReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditReservationQuery:
    """Selects audit reservations. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditReservation]) -> list[AuditReservation]:
        matched: list[AuditReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_reservations(store: AuditReservationStore, query: AuditReservationQuery) -> list[AuditReservation]:
    return query.apply(store.list())


class AuditReservationModifier(Protocol):
    """One step of the audit reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditReservation, value: float) -> float: ...


@dataclass
class FlaggedAuditReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAuditReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAuditReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAuditReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAuditReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelAuditReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AuditReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AuditReservationEngine:
    """Runs the audit reservation steps in order and keeps a trace of each."""

    steps: list[AuditReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditReservation) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[AuditReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_reservation_engine(flags: Registry) -> AuditReservationEngine:
    return AuditReservationEngine(
        steps=[FlaggedAuditReservationAdjuster(flags=flags, flag="audit-reservation-tiered", percent=3.8), PercentAuditReservationAdjuster(percent=-8.9), MinimumAuditReservationAdjuster(minimum=16.7), RoundingAuditReservationAdjuster(step=0.25), TieredAuditReservationAdjuster(bounds=[4557.0, 5427.0, 5902.0], rates=[1.2, 0.82, 0.84]), LabelAuditReservationAdjuster(factors={"online": 0.88})],
        trace=[],
        floor=3.3,
        ceiling=15526.8,
    )


@dataclass
class AuditReservationView:
    """How screens and exports show a audit reservation."""

    code: str
    label: str
    name: str
    currency: str
    margin: str
    active: str
    reviewer: str
    weight: str
    status_label: str


def to_audit_reservation_view(item: AuditReservation) -> AuditReservationView:
    return AuditReservationView(
        code=item.code,
        label=item.label,
        name=truncate(item.name, 80),
        currency=item.currency,
        margin=format(item.margin, ".2f"),
        active=f"{item.active}",
        reviewer=item.reviewer,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_audit_reservation_views(items: list[AuditReservation]) -> list[AuditReservationView]:
    views: list[AuditReservationView] = []
    for item in items:
        views.append(to_audit_reservation_view(item))
    return views


def sum_audit_reservation_view(view: AuditReservationView) -> float:
    parsed_margin = float(view.margin)
    parsed_weight = float(view.weight)
    return parsed_margin + parsed_weight


@dataclass
class AuditReservationReport:
    """Totals of audit reservations by label."""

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


def build_audit_reservation_report(
    title: str,
    items: list[AuditReservation],
    clock: Clock,
) -> AuditReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return AuditReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def audit_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def audit_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_purpose_targets_for_reservation(items: list[PrimaryPurposeTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_audit_reservations_from_target(items: list[PrimaryPurposeTarget]) -> list[AuditReservation]:
    out: list[AuditReservation] = []
    for item in items:
        derived = new_audit_reservation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_audit_reservation(item: AuditReservation) -> str:
    return normalize_manual_purpose_tier_code(item.code)
