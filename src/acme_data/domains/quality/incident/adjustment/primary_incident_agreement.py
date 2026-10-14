"""Primary incident agreements: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryIncidentAgreementStatus(StrEnum):
    """Where a primary incident agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryIncidentAgreement:
    """The record of a primary incident agreement and its current status."""

    code: str
    label: str
    created_at: int
    revision: int
    budget: float
    status: PrimaryIncidentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIncidentAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryIncidentAgreementStatus) -> bool:
        match self.status:
            case PrimaryIncidentAgreementStatus.PROPOSED:
                return next_ == PrimaryIncidentAgreementStatus.WITHDRAWN
            case PrimaryIncidentAgreementStatus.APPROVED:
                match next_:
                    case PrimaryIncidentAgreementStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryIncidentAgreementStatus.REJECTED:
                match next_:
                    case PrimaryIncidentAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryIncidentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary incident agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.revision) - float(self.created_at), 2)

    def copy(self) -> PrimaryIncidentAgreement:
        return PrimaryIncidentAgreement(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            revision=self.revision,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_incident_agreement(code: str, label: str) -> PrimaryIncidentAgreement:
    """Starts a primary incident agreement in status proposed."""
    return PrimaryIncidentAgreement(
        code=code,
        label=label,
        created_at=0,
        revision=0,
        budget=0.0,
        status=PrimaryIncidentAgreementStatus.PROPOSED,
    )


class PrimaryIncidentAgreementRule(Protocol):
    """A rule a primary incident agreement must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIncidentAgreement) -> list[str]: ...


@dataclass
class PrimaryIncidentAgreementLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryIncidentAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIncidentAgreementRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryIncidentAgreement) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class PrimaryIncidentAgreementRequiredCodeRule:
    message: str

    def check(self, item: PrimaryIncidentAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryIncidentAgreementValidator:
    """Runs every rule of a primary incident agreement."""

    rules: list[PrimaryIncidentAgreementRule]

    def validate(self, item: PrimaryIncidentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryIncidentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIncidentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_incident_agreement_validator() -> PrimaryIncidentAgreementValidator:
    return PrimaryIncidentAgreementValidator(
        rules=[PrimaryIncidentAgreementLabelLengthRule(max_length=80), PrimaryIncidentAgreementRevisionRangeRule(min=120, max=3600), PrimaryIncidentAgreementRequiredCodeRule(message="primary incident agreement needs this field")],
    )


class PrimaryIncidentAgreementStore(Protocol):
    """Keeps primary incident agreements by code."""

    def find(self, code: str) -> PrimaryIncidentAgreement | None: ...

    def save(self, item: PrimaryIncidentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryIncidentAgreement]: ...


@dataclass
class MemoryPrimaryIncidentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryIncidentAgreement]
    order: list[str]

    def find(self, code: str) -> PrimaryIncidentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryIncidentAgreement) -> None:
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

    def list(self) -> list[PrimaryIncidentAgreement]:
        out: list[PrimaryIncidentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_incident_agreement_store() -> PrimaryIncidentAgreementStore:
    return MemoryPrimaryIncidentAgreementStore(items={}, order=[])


@dataclass
class CachedPrimaryIncidentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryIncidentAgreementStore
    entries: dict[str, PrimaryIncidentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryIncidentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryIncidentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryIncidentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryIncidentAgreement]:
        return self.inner.list()


def new_cached_primary_incident_agreement_store(
    inner: MemoryPrimaryIncidentAgreementStore,
    ttl: int,
    clock: Clock,
) -> PrimaryIncidentAgreementStore:
    return CachedPrimaryIncidentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryIncidentAgreementQuery:
    """Selects primary incident agreements. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryIncidentAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryIncidentAgreement]) -> list[PrimaryIncidentAgreement]:
        matched: list[PrimaryIncidentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_incident_agreements(
    store: PrimaryIncidentAgreementStore,
    query: PrimaryIncidentAgreementQuery,
) -> list[PrimaryIncidentAgreement]:
    return query.apply(store.list())


@dataclass
class PrimaryIncidentAgreementReport:
    """Totals of primary incident agreements by label."""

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


def build_primary_incident_agreement_report(
    title: str,
    items: list[PrimaryIncidentAgreement],
    clock: Clock,
) -> PrimaryIncidentAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryIncidentAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_incident_agreement(score: float) -> str:
    """Names the band a primary incident agreement score falls in."""
    if score < 8.5:
        return "elevated"
    if score < 63.7:
        return "watch"
    if score < 64.0:
        return "critical"
    return "high"


def primary_incident_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
