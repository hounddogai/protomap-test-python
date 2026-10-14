"""Capped exposure reservations: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.reservation.guardrail_rule import GuardrailRule
from acme_data.domains.experimentation.guardrail.reservation.guardrail_template import guardrail_template_weight
from acme_data.domains.experimentation.metric.score.metric_adjustment import metric_adjustment_weight
from acme_data.domains.experimentation.metric.score.metric_template import MetricTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedExposureReservationStatus(StrEnum):
    """Where a capped exposure reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedExposureReservation:
    """A capped exposure reservation. Its code is unique within a tenant."""

    code: str
    title: str
    label: str
    visible: bool
    duration_minutes: int
    status: CappedExposureReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExposureReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedExposureReservationStatus) -> bool:
        match self.status:
            case CappedExposureReservationStatus.CREATED:
                match next_:
                    case CappedExposureReservationStatus.RETIRED:
                        return True
                return False
            case CappedExposureReservationStatus.VALIDATED:
                match next_:
                    case CappedExposureReservationStatus.PUBLISHED:
                        return True
                return False
            case CappedExposureReservationStatus.PUBLISHED:
                match next_:
                    case CappedExposureReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedExposureReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped exposure reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> CappedExposureReservation:
        return CappedExposureReservation(
            code=self.code,
            title=self.title,
            label=self.label,
            visible=self.visible,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_exposure_reservation(code: str, title: str) -> CappedExposureReservation:
    """Starts a capped exposure reservation in status created."""
    return CappedExposureReservation(
        code=code,
        title=title,
        label="",
        visible=False,
        duration_minutes=0,
        status=CappedExposureReservationStatus.CREATED,
    )


class CappedExposureReservationRule(Protocol):
    """A rule a capped exposure reservation must pass. Check returns its problems, or none."""

    def check(self, item: CappedExposureReservation) -> list[str]: ...


@dataclass
class CappedExposureReservationCodePrefixRule:
    prefix: str

    def check(self, item: CappedExposureReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedExposureReservationRequiredTitleRule:
    message: str

    def check(self, item: CappedExposureReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExposureReservationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CappedExposureReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class CappedExposureReservationVisibleGuardRule:
    limit: int

    def check(self, item: CappedExposureReservation) -> list[str]:
        if item.visible and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while visible"]
        return []


@dataclass
class CappedExposureReservationValidator:
    """Runs every rule of a capped exposure reservation."""

    rules: list[CappedExposureReservationRule]

    def validate(self, item: CappedExposureReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedExposureReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExposureReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_exposure_reservation_validator() -> CappedExposureReservationValidator:
    return CappedExposureReservationValidator(
        rules=[CappedExposureReservationCodePrefixRule(prefix="OPS"), CappedExposureReservationRequiredTitleRule(message="capped exposure reservation needs an entry"), CappedExposureReservationAllowedTitleRule(allowed=["default"]), CappedExposureReservationVisibleGuardRule(limit=86400)],
    )


class CappedExposureReservationStore(Protocol):
    """Keeps capped exposure reservations by code."""

    def find(self, code: str) -> CappedExposureReservation | None: ...

    def save(self, item: CappedExposureReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExposureReservation]: ...


@dataclass
class MemoryCappedExposureReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExposureReservation]
    order: list[str]

    def find(self, code: str) -> CappedExposureReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExposureReservation) -> None:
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

    def list(self) -> list[CappedExposureReservation]:
        out: list[CappedExposureReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_exposure_reservation_store() -> CappedExposureReservationStore:
    return MemoryCappedExposureReservationStore(items={}, order=[])


@dataclass
class CachedCappedExposureReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExposureReservationStore
    entries: dict[str, CappedExposureReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExposureReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExposureReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExposureReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExposureReservation]:
        return self.inner.list()


def new_cached_capped_exposure_reservation_store(
    inner: MemoryCappedExposureReservationStore,
    ttl: int,
    clock: Clock,
) -> CappedExposureReservationStore:
    return CachedCappedExposureReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExposureReservationQuery:
    """Selects capped exposure reservations. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExposureReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExposureReservation]) -> list[CappedExposureReservation]:
        matched: list[CappedExposureReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_exposure_reservations(
    store: CappedExposureReservationStore,
    query: CappedExposureReservationQuery,
) -> list[CappedExposureReservation]:
    return query.apply(store.list())


@dataclass
class CappedExposureReservationView:
    """How screens and exports show a capped exposure reservation."""

    code: str
    title_text: str
    label_text: str
    visible_text: str
    duration_minutes_text: str
    status_label: str


def to_capped_exposure_reservation_view(item: CappedExposureReservation) -> CappedExposureReservationView:
    return CappedExposureReservationView(
        code=item.code,
        title_text=item.title,
        label_text=item.label,
        visible_text=f"{item.visible}",
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_capped_exposure_reservation_views(
    items: list[CappedExposureReservation],
) -> list[CappedExposureReservationView]:
    views: list[CappedExposureReservationView] = []
    for item in items:
        views.append(to_capped_exposure_reservation_view(item))
    return views


def sum_capped_exposure_reservation_view(view: CappedExposureReservationView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_duration_minutes)


@dataclass
class CappedExposureReservationReport:
    """Totals of capped exposure reservations by title."""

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


def build_capped_exposure_reservation_report(
    title: str,
    items: list[CappedExposureReservation],
    clock: Clock,
) -> CappedExposureReservationReport:
    groups: dict[str, list[CappedExposureReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedExposureReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CappedExposureReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedExposureReservationService:
    """Moves capped exposure reservations through their life cycle and keeps a journal of what it did."""

    store: CappedExposureReservationStore
    validator: CappedExposureReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped exposure reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedExposureReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped exposure reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedExposureReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_capped_exposure_reservation_service(
    store: CappedExposureReservationStore,
    clock: Clock,
) -> CappedExposureReservationService:
    return CappedExposureReservationService(
        store=store,
        validator=default_capped_exposure_reservation_validator(),
        clock=clock,
        journal=[],
    )


def capped_exposure_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_capped_exposure_reservation_code(code: str) -> str:
    """Puts a capped exposure reservation code in its canonical CER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CER-"):
        return clean
    return f"CER-{clean.replace(' ', '-')}"


def classify_capped_exposure_reservation(score: float) -> str:
    """Names the band a capped exposure reservation score falls in."""
    if score < 7.4:
        return "ok"
    if score < 63.6:
        return "critical"
    if score < 84.8:
        return "minimal"
    return "watch"


def summarize_guardrail_rules_for_reservation(items: list[GuardrailRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_capped_exposure_reservations_from_rule(items: list[GuardrailRule]) -> list[CappedExposureReservation]:
    out: list[CappedExposureReservation] = []
    for item in items:
        derived = new_capped_exposure_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_capped_exposure_reservation(item: CappedExposureReservation) -> float:
    return guardrail_template_weight(7, True)


def summarize_metric_templates_for_reservation(items: list[MetricTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_capped_exposure_reservations_from_template(
    items: list[MetricTemplate],
) -> list[CappedExposureReservation]:
    out: list[CappedExposureReservation] = []
    for item in items:
        derived = new_capped_exposure_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_capped_exposure_reservation(item: CappedExposureReservation) -> float:
    return metric_adjustment_weight(9, True)
