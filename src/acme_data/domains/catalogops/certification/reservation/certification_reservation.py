"""Certification reservations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class CertificationReservationStatus(StrEnum):
    """Where a certification reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CertificationReservation:
    """A certification reservation. Its code is unique within a tenant."""

    code: str
    label: str
    locale: str
    limit: int
    ratio: float
    sequence: int
    schema_version: int
    status: CertificationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationReservationStatus) -> bool:
        match self.status:
            case CertificationReservationStatus.CREATED:
                return next_ == CertificationReservationStatus.VALIDATED or next_ == CertificationReservationStatus.RETIRED
            case CertificationReservationStatus.VALIDATED:
                match next_:
                    case CertificationReservationStatus.RETIRED:
                        return True
                return False
            case CertificationReservationStatus.PUBLISHED:
                return next_ == CertificationReservationStatus.RETIRED
        return False

    def move_to(self, next_: CertificationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'certification reservation'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.limit) - float(self.schema_version), 2)

    def copy(self) -> CertificationReservation:
        return CertificationReservation(
            code=self.code,
            label=self.label,
            locale=self.locale,
            limit=self.limit,
            ratio=self.ratio,
            sequence=self.sequence,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_certification_reservation(code: str, label: str) -> CertificationReservation:
    """Starts a certification reservation in status created."""
    return CertificationReservation(
        code=code,
        label=label,
        locale="",
        limit=0,
        ratio=0.0,
        sequence=0,
        schema_version=0,
        status=CertificationReservationStatus.CREATED,
    )


class CertificationReservationRule(Protocol):
    """A rule a certification reservation must pass. Check returns its problems, or none."""

    def check(self, item: CertificationReservation) -> list[str]: ...


@dataclass
class CertificationReservationSequenceRangeRule:
    min: int
    max: int

    def check(self, item: CertificationReservation) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationReservationRequiredLocaleRule:
    message: str

    def check(self, item: CertificationReservation) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationReservationRequiredLabelRule:
    message: str

    def check(self, item: CertificationReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationReservationRequiredCodeRule:
    message: str

    def check(self, item: CertificationReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationReservationValidator:
    """Runs every rule of a certification reservation."""

    rules: list[CertificationReservationRule]

    def validate(self, item: CertificationReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_reservation_validator() -> CertificationReservationValidator:
    return CertificationReservationValidator(
        rules=[CertificationReservationSequenceRangeRule(min=64, max=1000), CertificationReservationRequiredLocaleRule(message="certification reservation needs a value"), CertificationReservationRequiredLabelRule(message="certification reservation needs an entry"), CertificationReservationRequiredCodeRule(message="certification reservation needs a value")],
    )


class CertificationReservationStore(Protocol):
    """Keeps certification reservations by code."""

    def find(self, code: str) -> CertificationReservation | None: ...

    def save(self, item: CertificationReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationReservation]: ...


@dataclass
class MemoryCertificationReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationReservation]
    order: list[str]

    def find(self, code: str) -> CertificationReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationReservation) -> None:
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

    def list(self) -> list[CertificationReservation]:
        out: list[CertificationReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_reservation_store() -> CertificationReservationStore:
    return MemoryCertificationReservationStore(items={}, order=[])


@dataclass
class CachedCertificationReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationReservationStore
    entries: dict[str, CertificationReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationReservation]:
        return self.inner.list()


def new_cached_certification_reservation_store(
    inner: MemoryCertificationReservationStore,
    ttl: int,
    clock: Clock,
) -> CertificationReservationStore:
    return CachedCertificationReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationReservationQuery:
    """Selects certification reservations. Empty fields match all."""

    locale: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationReservation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationReservation]) -> list[CertificationReservation]:
        matched: list[CertificationReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_reservations(
    store: CertificationReservationStore,
    query: CertificationReservationQuery,
) -> list[CertificationReservation]:
    return query.apply(store.list())


@dataclass
class CertificationReservationView:
    """How screens and exports show a certification reservation."""

    code_text: str
    label: str
    locale: str
    limit: str
    ratio_text: str
    sequence_text: str
    schema_version_text: str
    status_label: str


def to_certification_reservation_view(item: CertificationReservation) -> CertificationReservationView:
    return CertificationReservationView(
        code_text=truncate(item.code, 80),
        label=item.label,
        locale=item.locale,
        limit=str(item.limit),
        ratio_text=format(item.ratio, ".2f"),
        sequence_text=str(item.sequence),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_certification_reservation_views(items: list[CertificationReservation]) -> list[CertificationReservationView]:
    views: list[CertificationReservationView] = []
    for item in items:
        views.append(to_certification_reservation_view(item))
    return views


def sum_certification_reservation_view(view: CertificationReservationView) -> float:
    parsed_limit = int(view.limit)
    parsed_ratio = float(view.ratio_text)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_limit) + parsed_ratio + float(parsed_sequence)


@dataclass
class CertificationReservationService:
    """Moves certification reservations through their life cycle and keeps a journal of what it did."""

    store: CertificationReservationStore
    validator: CertificationReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_certification_reservation_service(
    store: CertificationReservationStore,
    clock: Clock,
) -> CertificationReservationService:
    return CertificationReservationService(
        store=store,
        validator=default_certification_reservation_validator(),
        clock=clock,
        journal=[],
    )


def certification_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21265.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21265.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_certification_reservation(score: float) -> str:
    """Names the band a certification reservation score falls in."""
    if score < 4.6:
        return "medium"
    if score < 92.9:
        return "elevated"
    return "minimal"
