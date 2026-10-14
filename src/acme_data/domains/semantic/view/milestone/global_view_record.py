"""Global view records: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalViewRecordStatus(StrEnum):
    """Where a global view record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalViewRecord:
    """The record of a global view record and its current status."""

    code: str
    title: str
    external_ref: str
    column: str
    capacity: int
    ratio: float
    feature_name: str
    category: str
    cost: float
    freshness_hours: int
    status: GlobalViewRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalViewRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalViewRecordStatus) -> bool:
        match self.status:
            case GlobalViewRecordStatus.REQUESTED:
                match next_:
                    case GlobalViewRecordStatus.REVOKED:
                        return True
                return False
            case GlobalViewRecordStatus.GRANTED:
                match next_:
                    case GlobalViewRecordStatus.EXPIRED:
                        return True
                return False
            case GlobalViewRecordStatus.REVOKED:
                match next_:
                    case GlobalViewRecordStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalViewRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global view record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(self.cost - self.ratio, 2)

    def copy(self) -> GlobalViewRecord:
        return GlobalViewRecord(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            column=self.column,
            capacity=self.capacity,
            ratio=self.ratio,
            feature_name=self.feature_name,
            category=self.category,
            cost=self.cost,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_view_record(code: str, title: str) -> GlobalViewRecord:
    """Starts a global view record in status requested."""
    return GlobalViewRecord(
        code=code,
        title=title,
        external_ref="",
        column="",
        capacity=0,
        ratio=0.0,
        feature_name="",
        category="",
        cost=0.0,
        freshness_hours=0,
        status=GlobalViewRecordStatus.REQUESTED,
    )


class GlobalViewRecordRule(Protocol):
    """A rule a global view record must pass. Check returns its problems, or none."""

    def check(self, item: GlobalViewRecord) -> list[str]: ...


@dataclass
class GlobalViewRecordCostRangeRule:
    min: float
    max: float

    def check(self, item: GlobalViewRecord) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class GlobalViewRecordFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlobalViewRecord) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class GlobalViewRecordTitleLengthRule:
    max_length: int

    def check(self, item: GlobalViewRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalViewRecordAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: GlobalViewRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is duplicated"]
        return []


@dataclass
class GlobalViewRecordColumnLengthRule:
    max_length: int

    def check(self, item: GlobalViewRecord) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalViewRecordRequiredTitleRule:
    message: str

    def check(self, item: GlobalViewRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalViewRecordValidator:
    """Runs every rule of a global view record."""

    rules: list[GlobalViewRecordRule]

    def validate(self, item: GlobalViewRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalViewRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalViewRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_view_record_validator() -> GlobalViewRecordValidator:
    return GlobalViewRecordValidator(
        rules=[GlobalViewRecordCostRangeRule(min=7.5, max=3970.6), GlobalViewRecordFreshnessHoursRangeRule(min=32, max=80), GlobalViewRecordTitleLengthRule(max_length=32), GlobalViewRecordAllowedFeatureNameRule(allowed=["weighted"]), GlobalViewRecordColumnLengthRule(max_length=3600), GlobalViewRecordRequiredTitleRule(message="global view record needs an entry")],
    )


class GlobalViewRecordStore(Protocol):
    """Keeps global view records by code."""

    def find(self, code: str) -> GlobalViewRecord | None: ...

    def save(self, item: GlobalViewRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalViewRecord]: ...


@dataclass
class MemoryGlobalViewRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalViewRecord]
    order: list[str]

    def find(self, code: str) -> GlobalViewRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalViewRecord) -> None:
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

    def list(self) -> list[GlobalViewRecord]:
        out: list[GlobalViewRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_view_record_store() -> GlobalViewRecordStore:
    return MemoryGlobalViewRecordStore(items={}, order=[])


@dataclass
class CachedGlobalViewRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalViewRecordStore
    entries: dict[str, GlobalViewRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalViewRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalViewRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalViewRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalViewRecord]:
        return self.inner.list()


def new_cached_global_view_record_store(
    inner: MemoryGlobalViewRecordStore,
    ttl: int,
    clock: Clock,
) -> GlobalViewRecordStore:
    return CachedGlobalViewRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalViewRecordQuery:
    """Selects global view records. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalViewRecord) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalViewRecord]) -> list[GlobalViewRecord]:
        matched: list[GlobalViewRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_view_records(store: GlobalViewRecordStore, query: GlobalViewRecordQuery) -> list[GlobalViewRecord]:
    return query.apply(store.list())


@dataclass
class GlobalViewRecordReport:
    """Totals of global view records by category."""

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


def build_global_view_record_report(
    title: str,
    items: list[GlobalViewRecord],
    clock: Clock,
) -> GlobalViewRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return GlobalViewRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalViewRecordManager:
    """Moves global view records through their life cycle and keeps a journal of what it did."""

    store: GlobalViewRecordStore
    validator: GlobalViewRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global view record {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalViewRecordStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global view record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalViewRecordStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_global_view_record_manager(store: GlobalViewRecordStore, clock: Clock) -> GlobalViewRecordManager:
    return GlobalViewRecordManager(
        store=store,
        validator=default_global_view_record_validator(),
        clock=clock,
        journal=[],
    )


def normalize_global_view_record_code(code: str) -> str:
    """Puts a global view record code in its canonical GVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GVR-"):
        return clean
    return f"GVR-{clean.replace(' ', '-')}"


def global_view_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def global_view_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_global_view_record(score: float) -> str:
    """Names the band a global view record score falls in."""
    if score < 53.8:
        return "minimal"
    if score < 54.5:
        return "ok"
    return "low"
