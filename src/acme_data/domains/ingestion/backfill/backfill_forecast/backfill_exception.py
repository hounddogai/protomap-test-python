"""Backfill exceptions: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillExceptionStatus(StrEnum):
    """Where a backfill exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillException:
    """A backfill exception. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    archived: bool
    timezone: str
    attributes: dict[str, str]
    status: BackfillExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillExceptionStatus) -> bool:
        match self.status:
            case BackfillExceptionStatus.CREATED:
                return next_ == BackfillExceptionStatus.RETIRED
            case BackfillExceptionStatus.VALIDATED:
                match next_:
                    case BackfillExceptionStatus.PUBLISHED:
                        return True
                return False
            case BackfillExceptionStatus.PUBLISHED:
                match next_:
                    case BackfillExceptionStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> BackfillException:
        return BackfillException(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            archived=self.archived,
            timezone=self.timezone,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_backfill_exception(code: str, name: str) -> BackfillException:
    """Starts a backfill exception in status created."""
    return BackfillException(
        code=code,
        name=name,
        schema_version=0,
        archived=False,
        timezone="",
        attributes={},
        status=BackfillExceptionStatus.CREATED,
    )


class BackfillExceptionRule(Protocol):
    """A rule a backfill exception must pass. Check returns its problems, or none."""

    def check(self, item: BackfillException) -> list[str]: ...


@dataclass
class BackfillExceptionCodeLengthRule:
    max_length: int

    def check(self, item: BackfillException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillExceptionRequiredCodeRule:
    message: str

    def check(self, item: BackfillException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillExceptionArchivedGuardRule:
    limit: int

    def check(self, item: BackfillException) -> list[str]:
        if item.archived and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while archived"]
        return []


@dataclass
class BackfillExceptionAllowedNameRule:
    allowed: list[str]

    def check(self, item: BackfillException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class BackfillExceptionTimezoneLengthRule:
    max_length: int

    def check(self, item: BackfillException) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillExceptionValidator:
    """Runs every rule of a backfill exception."""

    rules: list[BackfillExceptionRule]

    def validate(self, item: BackfillException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_exception_validator() -> BackfillExceptionValidator:
    return BackfillExceptionValidator(
        rules=[BackfillExceptionCodeLengthRule(max_length=80), BackfillExceptionRequiredCodeRule(message="backfill exception needs a value"), BackfillExceptionArchivedGuardRule(limit=80), BackfillExceptionAllowedNameRule(allowed=[]), BackfillExceptionTimezoneLengthRule(max_length=80)],
    )


class BackfillExceptionStore(Protocol):
    """Keeps backfill exceptions by code."""

    def find(self, code: str) -> BackfillException | None: ...

    def save(self, item: BackfillException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillException]: ...


@dataclass
class MemoryBackfillExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillException]
    order: list[str]

    def find(self, code: str) -> BackfillException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillException) -> None:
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

    def list(self) -> list[BackfillException]:
        out: list[BackfillException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_exception_store() -> BackfillExceptionStore:
    return MemoryBackfillExceptionStore(items={}, order=[])


@dataclass
class CachedBackfillExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillExceptionStore
    entries: dict[str, BackfillException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillException]:
        return self.inner.list()


def new_cached_backfill_exception_store(
    inner: MemoryBackfillExceptionStore,
    ttl: int,
    clock: Clock,
) -> BackfillExceptionStore:
    return CachedBackfillExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillExceptionQuery:
    """Selects backfill exceptions. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillException]) -> list[BackfillException]:
        matched: list[BackfillException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_exceptions(
    store: BackfillExceptionStore,
    query: BackfillExceptionQuery,
) -> list[BackfillException]:
    return query.apply(store.list())


@dataclass
class BackfillExceptionView:
    """How screens and exports show a backfill exception."""

    code: str
    name: str
    schema_version_text: str
    archived_text: str
    timezone: str
    status_label: str


def to_backfill_exception_view(item: BackfillException) -> BackfillExceptionView:
    return BackfillExceptionView(
        code=item.code,
        name=item.name,
        schema_version_text=str(item.schema_version),
        archived_text=f"{item.archived}",
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_exception_views(items: list[BackfillException]) -> list[BackfillExceptionView]:
    views: list[BackfillExceptionView] = []
    for item in items:
        views.append(to_backfill_exception_view(item))
    return views


def sum_backfill_exception_view(view: BackfillExceptionView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_schema_version)


@dataclass
class BackfillExceptionReport:
    """Totals of backfill exceptions by name."""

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


def build_backfill_exception_report(
    title: str,
    items: list[BackfillException],
    clock: Clock,
) -> BackfillExceptionReport:
    groups: dict[str, list[BackfillException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BackfillExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def backfill_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_backfill_exception_code(code: str) -> str:
    """Puts a backfill exception code in its canonical BE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BE-"):
        return clean
    return f"BE-{clean.replace(' ', '-')}"


def backfill_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78440.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78440.0:
            break
        spent += amount
        accepted += 1
    return accepted
