"""Sync run agreements: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SyncRunAgreementStatus(StrEnum):
    """Where a sync run agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SyncRunAgreement:
    """A sync run agreement. Its code is unique within a tenant."""

    code: str
    name: str
    row_count: int
    timezone: str
    priority: int
    floor_value: float
    checksum: str
    partition: str
    status: SyncRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SyncRunAgreementStatus) -> bool:
        match self.status:
            case SyncRunAgreementStatus.PLANNED:
                match next_:
                    case SyncRunAgreementStatus.SCHEDULED | SyncRunAgreementStatus.COMPLETED:
                        return True
                return False
            case SyncRunAgreementStatus.SCHEDULED:
                return next_ == SyncRunAgreementStatus.IN_PROGRESS or next_ == SyncRunAgreementStatus.COMPLETED
            case SyncRunAgreementStatus.IN_PROGRESS:
                return next_ == SyncRunAgreementStatus.COMPLETED
            case SyncRunAgreementStatus.COMPLETED:
                return next_ == SyncRunAgreementStatus.CANCELLED
        return False

    def move_to(self, next_: SyncRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'sync run agreement'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.priority) + self.floor_value, 2)

    def copy(self) -> SyncRunAgreement:
        return SyncRunAgreement(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            timezone=self.timezone,
            priority=self.priority,
            floor_value=self.floor_value,
            checksum=self.checksum,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_agreement(code: str, name: str) -> SyncRunAgreement:
    """Starts a sync run agreement in status planned."""
    return SyncRunAgreement(
        code=code,
        name=name,
        row_count=0,
        timezone="",
        priority=0,
        floor_value=0.0,
        checksum="",
        partition="",
        status=SyncRunAgreementStatus.PLANNED,
    )


class SyncRunAgreementRule(Protocol):
    """A rule a sync run agreement must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunAgreement) -> list[str]: ...


@dataclass
class SyncRunAgreementRequiredNameRule:
    message: str

    def check(self, item: SyncRunAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunAgreementCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunAgreementFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunAgreement) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class SyncRunAgreementAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: SyncRunAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class SyncRunAgreementRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunAgreement) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class SyncRunAgreementChecksumLengthRule:
    max_length: int

    def check(self, item: SyncRunAgreement) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunAgreementValidator:
    """Runs every rule of a sync run agreement."""

    rules: list[SyncRunAgreementRule]

    def validate(self, item: SyncRunAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_agreement_validator() -> SyncRunAgreementValidator:
    return SyncRunAgreementValidator(
        rules=[SyncRunAgreementRequiredNameRule(message="sync run agreement needs an entry"), SyncRunAgreementCodePrefixRule(prefix="X"), SyncRunAgreementFloorValueRangeRule(min=1.1, max=3313.1), SyncRunAgreementAllowedChecksumRule(allowed=["capped"]), SyncRunAgreementRowCountRangeRule(min=32, max=120), SyncRunAgreementChecksumLengthRule(max_length=120)],
    )


class SyncRunAgreementStore(Protocol):
    """Keeps sync run agreements by code."""

    def find(self, code: str) -> SyncRunAgreement | None: ...

    def save(self, item: SyncRunAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunAgreement]: ...


@dataclass
class MemorySyncRunAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunAgreement]
    order: list[str]

    def find(self, code: str) -> SyncRunAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunAgreement) -> None:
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

    def list(self) -> list[SyncRunAgreement]:
        out: list[SyncRunAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_agreement_store() -> SyncRunAgreementStore:
    return MemorySyncRunAgreementStore(items={}, order=[])


@dataclass
class CachedSyncRunAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunAgreementStore
    entries: dict[str, SyncRunAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunAgreement]:
        return self.inner.list()


def new_cached_sync_run_agreement_store(
    inner: MemorySyncRunAgreementStore,
    ttl: int,
    clock: Clock,
) -> SyncRunAgreementStore:
    return CachedSyncRunAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunAgreementQuery:
    """Selects sync run agreements. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunAgreement]) -> list[SyncRunAgreement]:
        matched: list[SyncRunAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_agreements(store: SyncRunAgreementStore, query: SyncRunAgreementQuery) -> list[SyncRunAgreement]:
    return query.apply(store.list())


@dataclass
class SyncRunAgreementView:
    """How screens and exports show a sync run agreement."""

    code_text: str
    name: str
    row_count: str
    timezone_text: str
    priority: str
    floor_value: str
    checksum: str
    partition: str
    status_label: str


def to_sync_run_agreement_view(item: SyncRunAgreement) -> SyncRunAgreementView:
    return SyncRunAgreementView(
        code_text=item.code,
        name=item.name,
        row_count=str(item.row_count),
        timezone_text=item.timezone,
        priority=str(item.priority),
        floor_value=format(item.floor_value, ".2f"),
        checksum=truncate(item.checksum, 120),
        partition=truncate(item.partition, 64),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_agreement_views(items: list[SyncRunAgreement]) -> list[SyncRunAgreementView]:
    views: list[SyncRunAgreementView] = []
    for item in items:
        views.append(to_sync_run_agreement_view(item))
    return views


def sum_sync_run_agreement_view(view: SyncRunAgreementView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_priority = int(view.priority)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_row_count) + float(parsed_priority) + parsed_floor_value


@dataclass
class SyncRunAgreementReport:
    """Totals of sync run agreements by name."""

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


def build_sync_run_agreement_report(
    title: str,
    items: list[SyncRunAgreement],
    clock: Clock,
) -> SyncRunAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_sync_run_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_sync_run_agreement_code(code: str) -> str:
    """Puts a sync run agreement code in its canonical SRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRA-"):
        return clean
    return f"SRA-{clean.replace(' ', '-')}"
