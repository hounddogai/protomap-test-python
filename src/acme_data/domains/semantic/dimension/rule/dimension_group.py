"""Dimension groups: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionGroupStatus(StrEnum):
    """Where a dimension group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionGroup:
    """The record of a dimension group and its current status."""

    code: str
    name: str
    label: str
    contact_email: str
    dataset_id: str
    score: float
    status: DimensionGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionGroupStatus) -> bool:
        match self.status:
            case DimensionGroupStatus.PLANNED:
                return next_ == DimensionGroupStatus.CANCELLED
            case DimensionGroupStatus.SCHEDULED:
                match next_:
                    case DimensionGroupStatus.CANCELLED:
                        return True
                return False
            case DimensionGroupStatus.IN_PROGRESS:
                match next_:
                    case DimensionGroupStatus.CANCELLED:
                        return True
                return False
            case DimensionGroupStatus.COMPLETED:
                match next_:
                    case DimensionGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> DimensionGroup:
        return DimensionGroup(
            code=self.code,
            name=self.name,
            label=self.label,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_group(code: str, name: str) -> DimensionGroup:
    """Starts a dimension group in status planned."""
    return DimensionGroup(
        code=code,
        name=name,
        label="",
        contact_email="",
        dataset_id="",
        score=0.0,
        status=DimensionGroupStatus.PLANNED,
    )


class DimensionGroupRule(Protocol):
    """A rule a dimension group must pass. Check returns its problems, or none."""

    def check(self, item: DimensionGroup) -> list[str]: ...


@dataclass
class DimensionGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DimensionGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class DimensionGroupRequiredLabelRule:
    message: str

    def check(self, item: DimensionGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionGroupCodePrefixRule:
    prefix: str

    def check(self, item: DimensionGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionGroupRequiredNameRule:
    message: str

    def check(self, item: DimensionGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionGroupContactEmailLengthRule:
    max_length: int

    def check(self, item: DimensionGroup) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionGroupValidator:
    """Runs every rule of a dimension group."""

    rules: list[DimensionGroupRule]

    def validate(self, item: DimensionGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_group_validator() -> DimensionGroupValidator:
    return DimensionGroupValidator(
        rules=[DimensionGroupAllowedCodeRule(allowed=["pending"]), DimensionGroupRequiredLabelRule(message="dimension group needs an entry"), DimensionGroupCodePrefixRule(prefix="OPS"), DimensionGroupRequiredNameRule(message="dimension group needs a value"), DimensionGroupContactEmailLengthRule(max_length=255)],
    )


class DimensionGroupStore(Protocol):
    """Keeps dimension groups by code."""

    def find(self, code: str) -> DimensionGroup | None: ...

    def save(self, item: DimensionGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionGroup]: ...


@dataclass
class MemoryDimensionGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionGroup]
    order: list[str]

    def find(self, code: str) -> DimensionGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionGroup) -> None:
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

    def list(self) -> list[DimensionGroup]:
        out: list[DimensionGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_group_store() -> DimensionGroupStore:
    return MemoryDimensionGroupStore(items={}, order=[])


@dataclass
class CachedDimensionGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionGroupStore
    entries: dict[str, DimensionGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionGroup]:
        return self.inner.list()


def new_cached_dimension_group_store(
    inner: MemoryDimensionGroupStore,
    ttl: int,
    clock: Clock,
) -> DimensionGroupStore:
    return CachedDimensionGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionGroupQuery:
    """Selects dimension groups. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionGroup]) -> list[DimensionGroup]:
        matched: list[DimensionGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_groups(store: DimensionGroupStore, query: DimensionGroupQuery) -> list[DimensionGroup]:
    return query.apply(store.list())


@dataclass
class DimensionGroupView:
    """How screens and exports show a dimension group."""

    code: str
    name: str
    label_text: str
    contact_email_text: str
    dataset_id: str
    score: str
    status_label: str


def to_dimension_group_view(item: DimensionGroup) -> DimensionGroupView:
    return DimensionGroupView(
        code=item.code,
        name=item.name,
        label_text=item.label,
        contact_email_text=item.contact_email,
        dataset_id=item.dataset_id,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_group_views(items: list[DimensionGroup]) -> list[DimensionGroupView]:
    views: list[DimensionGroupView] = []
    for item in items:
        views.append(to_dimension_group_view(item))
    return views


def sum_dimension_group_view(view: DimensionGroupView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class DimensionGroupReport:
    """Totals of dimension groups by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_dimension_group_report(title: str, items: list[DimensionGroup], clock: Clock) -> DimensionGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DimensionGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_dimension_group_code(code: str) -> str:
    """Puts a dimension group code in its canonical DG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DG-"):
        return clean
    return f"DG-{clean.replace(' ', '-')}"


def dimension_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_dimension_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_dimension_group(score: float) -> str:
    """Names the band a dimension group score falls in."""
    if score < 17.0:
        return "medium"
    if score < 63.2:
        return "ok"
    return "low"
