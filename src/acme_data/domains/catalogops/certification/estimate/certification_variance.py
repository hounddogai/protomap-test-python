"""Certification variances: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.score.lenient_certification_score import (
    lenient_certification_score_bucket,
)
from acme_data.domains.catalogops.certification.score.weighted_certification_reservation import (
    WeightedCertificationReservation,
)
from acme_data.domains.catalogops.classification.agreement.capped_classification_score import (
    CappedClassificationScore,
    normalize_capped_classification_score_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationVarianceStatus(StrEnum):
    """Where a certification variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationVariance:
    """A certification variance. Its code is unique within a tenant."""

    code: str
    name: str
    notes: str
    label: str
    bytes_scanned: int
    score: float
    attempts: int
    attributes: dict[str, str]
    floor_value: float
    locale: str
    status: CertificationVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationVarianceStatus) -> bool:
        match self.status:
            case CertificationVarianceStatus.OPEN:
                return next_ == CertificationVarianceStatus.RESOLVED or next_ == CertificationVarianceStatus.ARCHIVED
            case CertificationVarianceStatus.IN_REVIEW:
                match next_:
                    case CertificationVarianceStatus.REOPENED | CertificationVarianceStatus.ARCHIVED:
                        return True
                return False
            case CertificationVarianceStatus.RESOLVED:
                return next_ == CertificationVarianceStatus.REOPENED
            case CertificationVarianceStatus.REOPENED:
                return next_ == CertificationVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: CertificationVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.attempts) + float(self.bytes_scanned), 2)

    def copy(self) -> CertificationVariance:
        return CertificationVariance(
            code=self.code,
            name=self.name,
            notes=self.notes,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            score=self.score,
            attempts=self.attempts,
            attributes=self.attributes,
            floor_value=self.floor_value,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_certification_variance(code: str, name: str) -> CertificationVariance:
    """Starts a certification variance in status open."""
    return CertificationVariance(
        code=code,
        name=name,
        notes="",
        label="",
        bytes_scanned=0,
        score=0.0,
        attempts=0,
        attributes={},
        floor_value=0.0,
        locale="",
        status=CertificationVarianceStatus.OPEN,
    )


class CertificationVarianceRule(Protocol):
    """A rule a certification variance must pass. Check returns its problems, or none."""

    def check(self, item: CertificationVariance) -> list[str]: ...


@dataclass
class CertificationVarianceAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: CertificationVariance) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class CertificationVarianceCodePrefixRule:
    prefix: str

    def check(self, item: CertificationVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationVarianceAllowedNotesRule:
    allowed: list[str]

    def check(self, item: CertificationVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is missing"]
        return []


@dataclass
class CertificationVarianceNotesLengthRule:
    max_length: int

    def check(self, item: CertificationVariance) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationVarianceValidator:
    """Runs every rule of a certification variance."""

    rules: list[CertificationVarianceRule]

    def validate(self, item: CertificationVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_variance_validator() -> CertificationVarianceValidator:
    return CertificationVarianceValidator(
        rules=[CertificationVarianceAttemptsRangeRule(min=64, max=3600), CertificationVarianceCodePrefixRule(prefix="REF"), CertificationVarianceAllowedNotesRule(allowed=["global", "primary"]), CertificationVarianceNotesLengthRule(max_length=86400)],
    )


class CertificationVarianceStore(Protocol):
    """Keeps certification variances by code."""

    def find(self, code: str) -> CertificationVariance | None: ...

    def save(self, item: CertificationVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationVariance]: ...


@dataclass
class MemoryCertificationVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationVariance]
    order: list[str]

    def find(self, code: str) -> CertificationVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationVariance) -> None:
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

    def list(self) -> list[CertificationVariance]:
        out: list[CertificationVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_variance_store() -> CertificationVarianceStore:
    return MemoryCertificationVarianceStore(items={}, order=[])


@dataclass
class CachedCertificationVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationVarianceStore
    entries: dict[str, CertificationVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationVariance]:
        return self.inner.list()


def new_cached_certification_variance_store(
    inner: MemoryCertificationVarianceStore,
    ttl: int,
    clock: Clock,
) -> CertificationVarianceStore:
    return CachedCertificationVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationVarianceQuery:
    """Selects certification variances. Empty fields match all."""

    locale: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationVariance]) -> list[CertificationVariance]:
        matched: list[CertificationVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_variances(
    store: CertificationVarianceStore,
    query: CertificationVarianceQuery,
) -> list[CertificationVariance]:
    return query.apply(store.list())


@dataclass
class CertificationVarianceReport:
    """Totals of certification variances by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_certification_variance_report(
    title: str,
    items: list[CertificationVariance],
    clock: Clock,
) -> CertificationVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return CertificationVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationVarianceManager:
    """Moves certification variances through their life cycle and keeps a journal of what it did."""

    store: CertificationVarianceStore
    validator: CertificationVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_certification_variance_manager(
    store: CertificationVarianceStore,
    clock: Clock,
) -> CertificationVarianceManager:
    return CertificationVarianceManager(
        store=store,
        validator=default_certification_variance_validator(),
        clock=clock,
        journal=[],
    )


def certification_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_certification_variance(score: float) -> str:
    """Names the band a certification variance score falls in."""
    if score < 7.9:
        return "critical"
    if score < 58.9:
        return "watch"
    if score < 81.3:
        return "high"
    return "elevated"


def certification_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def certification_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_capped_classification_scores_for_variance(items: list[CappedClassificationScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_certification_variances_from_score(
    items: list[CappedClassificationScore],
) -> list[CertificationVariance]:
    out: list[CertificationVariance] = []
    for item in items:
        derived = new_certification_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_certification_variance(item: CertificationVariance) -> str:
    return normalize_capped_classification_score_code(item.code)


def summarize_weighted_certification_reservations_for_variance(
    items: list[WeightedCertificationReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_certification_variances_from_reservation(
    items: list[WeightedCertificationReservation],
) -> list[CertificationVariance]:
    out: list[CertificationVariance] = []
    for item in items:
        derived = new_certification_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_certification_variance(item: CertificationVariance) -> str:
    return lenient_certification_score_bucket(item.projected_load())
