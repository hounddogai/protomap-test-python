"""Capped incident agreements: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedIncidentAgreementStatus(StrEnum):
    """Where a capped incident agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedIncidentAgreement:
    """The record of a capped incident agreement and its current status."""

    code: str
    name: str
    schema_version: int
    sample_rate: float
    active: bool
    approved: bool
    category: str
    priority: int
    unit: str
    status: CappedIncidentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentAgreementStatus) -> bool:
        match self.status:
            case CappedIncidentAgreementStatus.PLANNED:
                return next_ == CappedIncidentAgreementStatus.IN_PROGRESS
            case CappedIncidentAgreementStatus.SCHEDULED:
                return next_ == CappedIncidentAgreementStatus.COMPLETED
            case CappedIncidentAgreementStatus.IN_PROGRESS:
                match next_:
                    case CappedIncidentAgreementStatus.CANCELLED:
                        return True
                return False
            case CappedIncidentAgreementStatus.COMPLETED:
                match next_:
                    case CappedIncidentAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedIncidentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'capped incident agreement'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.schema_version) + float(self.priority), 2)

    def copy(self) -> CappedIncidentAgreement:
        return CappedIncidentAgreement(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            sample_rate=self.sample_rate,
            active=self.active,
            approved=self.approved,
            category=self.category,
            priority=self.priority,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_incident_agreement(code: str, name: str) -> CappedIncidentAgreement:
    """Starts a capped incident agreement in status planned."""
    return CappedIncidentAgreement(
        code=code,
        name=name,
        schema_version=0,
        sample_rate=0.0,
        active=False,
        approved=False,
        category="",
        priority=0,
        unit="",
        status=CappedIncidentAgreementStatus.PLANNED,
    )


class CappedIncidentAgreementRule(Protocol):
    """A rule a capped incident agreement must pass. Check returns its problems, or none."""

    def check(self, item: CappedIncidentAgreement) -> list[str]: ...


@dataclass
class CappedIncidentAgreementSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedIncidentAgreement) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentAgreementRequiredUnitRule:
    message: str

    def check(self, item: CappedIncidentAgreement) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentAgreementAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: CappedIncidentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is duplicated"]
        return []


@dataclass
class CappedIncidentAgreementPriorityRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentAgreement) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentAgreementRequiredCategoryRule:
    message: str

    def check(self, item: CappedIncidentAgreement) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentAgreementRequiredNameRule:
    message: str

    def check(self, item: CappedIncidentAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentAgreementValidator:
    """Runs every rule of a capped incident agreement."""

    rules: list[CappedIncidentAgreementRule]

    def validate(self, item: CappedIncidentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedIncidentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIncidentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_incident_agreement_validator() -> CappedIncidentAgreementValidator:
    return CappedIncidentAgreementValidator(
        rules=[CappedIncidentAgreementSampleRateRangeRule(min=1.4, max=1332.6), CappedIncidentAgreementRequiredUnitRule(message="capped incident agreement needs an entry"), CappedIncidentAgreementAllowedCategoryRule(allowed=["capped"]), CappedIncidentAgreementPriorityRangeRule(min=32, max=32), CappedIncidentAgreementRequiredCategoryRule(message="capped incident agreement needs an entry"), CappedIncidentAgreementRequiredNameRule(message="capped incident agreement needs an entry")],
    )


class CappedIncidentAgreementStore(Protocol):
    """Keeps capped incident agreements by code."""

    def find(self, code: str) -> CappedIncidentAgreement | None: ...

    def save(self, item: CappedIncidentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIncidentAgreement]: ...


@dataclass
class MemoryCappedIncidentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIncidentAgreement]
    order: list[str]

    def find(self, code: str) -> CappedIncidentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIncidentAgreement) -> None:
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

    def list(self) -> list[CappedIncidentAgreement]:
        out: list[CappedIncidentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_incident_agreement_store() -> CappedIncidentAgreementStore:
    return MemoryCappedIncidentAgreementStore(items={}, order=[])


@dataclass
class CachedCappedIncidentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIncidentAgreementStore
    entries: dict[str, CappedIncidentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIncidentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIncidentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIncidentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIncidentAgreement]:
        return self.inner.list()


def new_cached_capped_incident_agreement_store(
    inner: MemoryCappedIncidentAgreementStore,
    ttl: int,
    clock: Clock,
) -> CappedIncidentAgreementStore:
    return CachedCappedIncidentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIncidentAgreementQuery:
    """Selects capped incident agreements. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIncidentAgreement) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIncidentAgreement]) -> list[CappedIncidentAgreement]:
        matched: list[CappedIncidentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_incident_agreements(
    store: CappedIncidentAgreementStore,
    query: CappedIncidentAgreementQuery,
) -> list[CappedIncidentAgreement]:
    return query.apply(store.list())


@dataclass
class CappedIncidentAgreementView:
    """How screens and exports show a capped incident agreement."""

    code_text: str
    name: str
    schema_version_text: str
    sample_rate: str
    active: str
    approved: str
    category_text: str
    priority_text: str
    unit: str
    status_label: str


def to_capped_incident_agreement_view(item: CappedIncidentAgreement) -> CappedIncidentAgreementView:
    return CappedIncidentAgreementView(
        code_text=truncate(item.code, 80),
        name=item.name,
        schema_version_text=str(item.schema_version),
        sample_rate=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        approved=f"{item.approved}",
        category_text=item.category,
        priority_text=str(item.priority),
        unit=truncate(item.unit, 64),
        status_label=f"{item.status}".upper(),
    )


def to_capped_incident_agreement_views(items: list[CappedIncidentAgreement]) -> list[CappedIncidentAgreementView]:
    views: list[CappedIncidentAgreementView] = []
    for item in items:
        views.append(to_capped_incident_agreement_view(item))
    return views


def sum_capped_incident_agreement_view(view: CappedIncidentAgreementView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_priority = int(view.priority_text)
    return float(parsed_schema_version) + parsed_sample_rate + float(parsed_priority)


@dataclass
class CappedIncidentAgreementReport:
    """Totals of capped incident agreements by category."""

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


def build_capped_incident_agreement_report(
    title: str,
    items: list[CappedIncidentAgreement],
    clock: Clock,
) -> CappedIncidentAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedIncidentAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedIncidentAgreementManager:
    """Moves capped incident agreements through their life cycle and keeps a journal of what it did."""

    store: CappedIncidentAgreementStore
    validator: CappedIncidentAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped incident agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedIncidentAgreementStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped incident agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedIncidentAgreementStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_capped_incident_agreement_manager(
    store: CappedIncidentAgreementStore,
    clock: Clock,
) -> CappedIncidentAgreementManager:
    return CappedIncidentAgreementManager(
        store=store,
        validator=default_capped_incident_agreement_validator(),
        clock=clock,
        journal=[],
    )


def normalize_capped_incident_agreement_code(code: str) -> str:
    """Puts a capped incident agreement code in its canonical CIA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CIA-"):
        return clean
    return f"CIA-{clean.replace(' ', '-')}"


def capped_incident_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_incident_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
