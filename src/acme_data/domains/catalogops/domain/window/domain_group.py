"""Domain groups: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainGroupStatus(StrEnum):
    """Where a domain group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DomainGroup:
    """A domain group. Its code is unique within a tenant."""

    code: str
    name: str
    unit: str
    discount: float
    expires_at: int
    freshness_hours: int
    owner_id: str
    country: str
    attributes: dict[str, str]
    schema_version: int
    notes: str
    status: DomainGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DomainGroupStatus) -> bool:
        match self.status:
            case DomainGroupStatus.CREATED:
                match next_:
                    case DomainGroupStatus.PUBLISHED:
                        return True
                return False
            case DomainGroupStatus.VALIDATED:
                match next_:
                    case DomainGroupStatus.PUBLISHED | DomainGroupStatus.RETIRED:
                        return True
                return False
            case DomainGroupStatus.PUBLISHED:
                return next_ == DomainGroupStatus.RETIRED
        return False

    def move_to(self, next_: DomainGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'domain group'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(self.discount - float(self.expires_at), 2)

    def copy(self) -> DomainGroup:
        return DomainGroup(
            code=self.code,
            name=self.name,
            unit=self.unit,
            discount=self.discount,
            expires_at=self.expires_at,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            country=self.country,
            attributes=self.attributes,
            schema_version=self.schema_version,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_domain_group(code: str, name: str) -> DomainGroup:
    """Starts a domain group in status created."""
    return DomainGroup(
        code=code,
        name=name,
        unit="",
        discount=0.0,
        expires_at=0,
        freshness_hours=0,
        owner_id="",
        country="",
        attributes={},
        schema_version=0,
        notes="",
        status=DomainGroupStatus.CREATED,
    )


class DomainGroupRule(Protocol):
    """A rule a domain group must pass. Check returns its problems, or none."""

    def check(self, item: DomainGroup) -> list[str]: ...


@dataclass
class DomainGroupOwnerIdLengthRule:
    max_length: int

    def check(self, item: DomainGroup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainGroupCodeLengthRule:
    max_length: int

    def check(self, item: DomainGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainGroupDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DomainGroup) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class DomainGroupValidator:
    """Runs every rule of a domain group."""

    rules: list[DomainGroupRule]

    def validate(self, item: DomainGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_group_validator() -> DomainGroupValidator:
    return DomainGroupValidator(
        rules=[DomainGroupOwnerIdLengthRule(max_length=1000), DomainGroupCodeLengthRule(max_length=16), DomainGroupDiscountRangeRule(min=4.4, max=3372.0)],
    )


class DomainGroupStore(Protocol):
    """Keeps domain groups by code."""

    def find(self, code: str) -> DomainGroup | None: ...

    def save(self, item: DomainGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainGroup]: ...


@dataclass
class MemoryDomainGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainGroup]
    order: list[str]

    def find(self, code: str) -> DomainGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainGroup) -> None:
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

    def list(self) -> list[DomainGroup]:
        out: list[DomainGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_group_store() -> DomainGroupStore:
    return MemoryDomainGroupStore(items={}, order=[])


@dataclass
class CachedDomainGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainGroupStore
    entries: dict[str, DomainGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainGroup]:
        return self.inner.list()


def new_cached_domain_group_store(inner: MemoryDomainGroupStore, ttl: int, clock: Clock) -> DomainGroupStore:
    return CachedDomainGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainGroupQuery:
    """Selects domain groups. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainGroup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainGroup]) -> list[DomainGroup]:
        matched: list[DomainGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_groups(store: DomainGroupStore, query: DomainGroupQuery) -> list[DomainGroup]:
    return query.apply(store.list())


@dataclass
class DomainGroupView:
    """How screens and exports show a domain group."""

    code: str
    name: str
    unit: str
    discount_text: str
    expires_at: str
    freshness_hours_text: str
    owner_id_text: str
    country: str
    schema_version_text: str
    notes: str
    status_label: str


def to_domain_group_view(item: DomainGroup) -> DomainGroupView:
    return DomainGroupView(
        code=item.code,
        name=item.name,
        unit=item.unit,
        discount_text=format(item.discount, ".2f"),
        expires_at=str(item.expires_at),
        freshness_hours_text=str(item.freshness_hours),
        owner_id_text=truncate(item.owner_id, 64),
        country=item.country,
        schema_version_text=str(item.schema_version),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_domain_group_views(items: list[DomainGroup]) -> list[DomainGroupView]:
    views: list[DomainGroupView] = []
    for item in items:
        views.append(to_domain_group_view(item))
    return views


def sum_domain_group_view(view: DomainGroupView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_expires_at = int(view.expires_at)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_discount + float(parsed_expires_at) + float(parsed_freshness_hours)


@dataclass
class DomainGroupReport:
    """Totals of domain groups by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_domain_group_report(title: str, items: list[DomainGroup], clock: Clock) -> DomainGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return DomainGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98686.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98686.0:
            break
        spent += amount
        accepted += 1
    return accepted


def domain_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
