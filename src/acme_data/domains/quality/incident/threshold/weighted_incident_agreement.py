"""Weighted incident agreements: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedIncidentAgreementStatus(StrEnum):
    """Where a weighted incident agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedIncidentAgreement:
    """The record of a weighted incident agreement and its current status."""

    code: str
    title: str
    partition: str
    timezone: str
    amount: float
    locale: str
    description: str
    version: int
    row_count: int
    status: WeightedIncidentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIncidentAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedIncidentAgreementStatus) -> bool:
        match self.status:
            case WeightedIncidentAgreementStatus.DRAFT:
                return next_ == WeightedIncidentAgreementStatus.SUSPENDED
            case WeightedIncidentAgreementStatus.PENDING:
                match next_:
                    case WeightedIncidentAgreementStatus.SUSPENDED:
                        return True
                return False
            case WeightedIncidentAgreementStatus.ACTIVE:
                match next_:
                    case WeightedIncidentAgreementStatus.SUSPENDED | WeightedIncidentAgreementStatus.CLOSED:
                        return True
                return False
            case WeightedIncidentAgreementStatus.SUSPENDED:
                match next_:
                    case WeightedIncidentAgreementStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedIncidentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted incident agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(float(self.version) * self.amount, 2)

    def copy(self) -> WeightedIncidentAgreement:
        return WeightedIncidentAgreement(
            code=self.code,
            title=self.title,
            partition=self.partition,
            timezone=self.timezone,
            amount=self.amount,
            locale=self.locale,
            description=self.description,
            version=self.version,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_incident_agreement(code: str, title: str) -> WeightedIncidentAgreement:
    """Starts a weighted incident agreement in status draft."""
    return WeightedIncidentAgreement(
        code=code,
        title=title,
        partition="",
        timezone="",
        amount=0.0,
        locale="",
        description="",
        version=0,
        row_count=0,
        status=WeightedIncidentAgreementStatus.DRAFT,
    )


class WeightedIncidentAgreementRule(Protocol):
    """A rule a weighted incident agreement must pass. Check returns its problems, or none."""

    def check(self, item: WeightedIncidentAgreement) -> list[str]: ...


@dataclass
class WeightedIncidentAgreementVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedIncidentAgreement) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class WeightedIncidentAgreementRequiredTimezoneRule:
    message: str

    def check(self, item: WeightedIncidentAgreement) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedIncidentAgreementTitleLengthRule:
    max_length: int

    def check(self, item: WeightedIncidentAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIncidentAgreementTimezoneLengthRule:
    max_length: int

    def check(self, item: WeightedIncidentAgreement) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIncidentAgreementValidator:
    """Runs every rule of a weighted incident agreement."""

    rules: list[WeightedIncidentAgreementRule]

    def validate(self, item: WeightedIncidentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedIncidentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedIncidentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_incident_agreement_validator() -> WeightedIncidentAgreementValidator:
    return WeightedIncidentAgreementValidator(
        rules=[WeightedIncidentAgreementVersionRangeRule(min=80, max=3600), WeightedIncidentAgreementRequiredTimezoneRule(message="weighted incident agreement needs an entry"), WeightedIncidentAgreementTitleLengthRule(max_length=255), WeightedIncidentAgreementTimezoneLengthRule(max_length=255)],
    )


class WeightedIncidentAgreementStore(Protocol):
    """Keeps weighted incident agreements by code."""

    def find(self, code: str) -> WeightedIncidentAgreement | None: ...

    def save(self, item: WeightedIncidentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIncidentAgreement]: ...


@dataclass
class MemoryWeightedIncidentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIncidentAgreement]
    order: list[str]

    def find(self, code: str) -> WeightedIncidentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIncidentAgreement) -> None:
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

    def list(self) -> list[WeightedIncidentAgreement]:
        out: list[WeightedIncidentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_incident_agreement_store() -> WeightedIncidentAgreementStore:
    return MemoryWeightedIncidentAgreementStore(items={}, order=[])


@dataclass
class CachedWeightedIncidentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIncidentAgreementStore
    entries: dict[str, WeightedIncidentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIncidentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIncidentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIncidentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIncidentAgreement]:
        return self.inner.list()


def new_cached_weighted_incident_agreement_store(
    inner: MemoryWeightedIncidentAgreementStore,
    ttl: int,
    clock: Clock,
) -> WeightedIncidentAgreementStore:
    return CachedWeightedIncidentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIncidentAgreementQuery:
    """Selects weighted incident agreements. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIncidentAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIncidentAgreement]) -> list[WeightedIncidentAgreement]:
        matched: list[WeightedIncidentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_incident_agreements(
    store: WeightedIncidentAgreementStore,
    query: WeightedIncidentAgreementQuery,
) -> list[WeightedIncidentAgreement]:
    return query.apply(store.list())


@dataclass
class WeightedIncidentAgreementView:
    """How screens and exports show a weighted incident agreement."""

    code: str
    title: str
    partition: str
    timezone_text: str
    amount: str
    locale_text: str
    description: str
    version: str
    row_count_text: str
    status_label: str


def to_weighted_incident_agreement_view(item: WeightedIncidentAgreement) -> WeightedIncidentAgreementView:
    return WeightedIncidentAgreementView(
        code=item.code,
        title=item.title,
        partition=truncate(item.partition, 80),
        timezone_text=item.timezone,
        amount=format(item.amount, ".2f"),
        locale_text=item.locale,
        description=item.description,
        version=str(item.version),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_incident_agreement_views(
    items: list[WeightedIncidentAgreement],
) -> list[WeightedIncidentAgreementView]:
    views: list[WeightedIncidentAgreementView] = []
    for item in items:
        views.append(to_weighted_incident_agreement_view(item))
    return views


def sum_weighted_incident_agreement_view(view: WeightedIncidentAgreementView) -> float:
    parsed_amount = float(view.amount)
    parsed_version = int(view.version)
    parsed_row_count = int(view.row_count_text)
    return parsed_amount + float(parsed_version) + float(parsed_row_count)


@dataclass
class WeightedIncidentAgreementReport:
    """Totals of weighted incident agreements by locale."""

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


def build_weighted_incident_agreement_report(
    title: str,
    items: list[WeightedIncidentAgreement],
    clock: Clock,
) -> WeightedIncidentAgreementReport:
    groups: dict[str, list[WeightedIncidentAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedIncidentAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return WeightedIncidentAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedIncidentAgreementManager:
    """Moves weighted incident agreements through their life cycle and keeps a journal of what it did."""

    store: WeightedIncidentAgreementStore
    validator: WeightedIncidentAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted incident agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedIncidentAgreementStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted incident agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedIncidentAgreementStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_weighted_incident_agreement_manager(
    store: WeightedIncidentAgreementStore,
    clock: Clock,
) -> WeightedIncidentAgreementManager:
    return WeightedIncidentAgreementManager(
        store=store,
        validator=default_weighted_incident_agreement_validator(),
        clock=clock,
        journal=[],
    )


def normalize_weighted_incident_agreement_code(code: str) -> str:
    """Puts a weighted incident agreement code in its canonical WIA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WIA-"):
        return clean
    return f"WIA-{clean.replace(' ', '-')}"


def weighted_incident_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
