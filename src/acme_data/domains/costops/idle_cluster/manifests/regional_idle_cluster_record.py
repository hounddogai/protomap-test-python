"""Regional idle cluster records: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.slot.warehouse_credit_request import (
    WarehouseCreditRequest,
    classify_warehouse_credit_request,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalIdleClusterRecordStatus(StrEnum):
    """Where a regional idle cluster record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalIdleClusterRecord:
    """A regional idle cluster record as the idle cluster team keeps it."""

    code: str
    name: str
    threshold: float
    batch_size: int
    maximum: float
    notes: str
    status: RegionalIdleClusterRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIdleClusterRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalIdleClusterRecordStatus) -> bool:
        match self.status:
            case RegionalIdleClusterRecordStatus.PLANNED:
                return next_ == RegionalIdleClusterRecordStatus.SCHEDULED
            case RegionalIdleClusterRecordStatus.SCHEDULED:
                match next_:
                    case RegionalIdleClusterRecordStatus.IN_PROGRESS:
                        return True
                return False
            case RegionalIdleClusterRecordStatus.IN_PROGRESS:
                return next_ == RegionalIdleClusterRecordStatus.COMPLETED
            case RegionalIdleClusterRecordStatus.COMPLETED:
                return next_ == RegionalIdleClusterRecordStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalIdleClusterRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional idle cluster record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional idle cluster record'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.threshold - self.maximum, 2)

    def copy(self) -> RegionalIdleClusterRecord:
        return RegionalIdleClusterRecord(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            batch_size=self.batch_size,
            maximum=self.maximum,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_idle_cluster_record(code: str, name: str) -> RegionalIdleClusterRecord:
    """Starts a regional idle cluster record in status planned."""
    return RegionalIdleClusterRecord(
        code=code,
        name=name,
        threshold=0.0,
        batch_size=0,
        maximum=0.0,
        notes="",
        status=RegionalIdleClusterRecordStatus.PLANNED,
    )


class RegionalIdleClusterRecordRule(Protocol):
    """A rule a regional idle cluster record must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIdleClusterRecord) -> list[str]: ...


@dataclass
class RegionalIdleClusterRecordCodePrefixRule:
    prefix: str

    def check(self, item: RegionalIdleClusterRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalIdleClusterRecordRequiredCodeRule:
    message: str

    def check(self, item: RegionalIdleClusterRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIdleClusterRecordBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RegionalIdleClusterRecord) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RegionalIdleClusterRecordValidator:
    """Runs every rule of a regional idle cluster record."""

    rules: list[RegionalIdleClusterRecordRule]

    def validate(self, item: RegionalIdleClusterRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalIdleClusterRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIdleClusterRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_idle_cluster_record_validator() -> RegionalIdleClusterRecordValidator:
    return RegionalIdleClusterRecordValidator(
        rules=[RegionalIdleClusterRecordCodePrefixRule(prefix="REF"), RegionalIdleClusterRecordRequiredCodeRule(message="regional idle cluster record needs an entry"), RegionalIdleClusterRecordBatchSizeRangeRule(min=16, max=86400)],
    )


class RegionalIdleClusterRecordStore(Protocol):
    """Keeps regional idle cluster records by code."""

    def find(self, code: str) -> RegionalIdleClusterRecord | None: ...

    def save(self, item: RegionalIdleClusterRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIdleClusterRecord]: ...


@dataclass
class MemoryRegionalIdleClusterRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIdleClusterRecord]
    order: list[str]

    def find(self, code: str) -> RegionalIdleClusterRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIdleClusterRecord) -> None:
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

    def list(self) -> list[RegionalIdleClusterRecord]:
        out: list[RegionalIdleClusterRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_idle_cluster_record_store() -> RegionalIdleClusterRecordStore:
    return MemoryRegionalIdleClusterRecordStore(items={}, order=[])


@dataclass
class CachedRegionalIdleClusterRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIdleClusterRecordStore
    entries: dict[str, RegionalIdleClusterRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIdleClusterRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIdleClusterRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIdleClusterRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIdleClusterRecord]:
        return self.inner.list()


def new_cached_regional_idle_cluster_record_store(
    inner: MemoryRegionalIdleClusterRecordStore,
    ttl: int,
    clock: Clock,
) -> RegionalIdleClusterRecordStore:
    return CachedRegionalIdleClusterRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIdleClusterRecordQuery:
    """Selects regional idle cluster records. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIdleClusterRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIdleClusterRecord]) -> list[RegionalIdleClusterRecord]:
        matched: list[RegionalIdleClusterRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_idle_cluster_records(
    store: RegionalIdleClusterRecordStore,
    query: RegionalIdleClusterRecordQuery,
) -> list[RegionalIdleClusterRecord]:
    return query.apply(store.list())


@dataclass
class RegionalIdleClusterRecordView:
    """How screens and exports show a regional idle cluster record."""

    code_text: str
    name: str
    threshold: str
    batch_size_text: str
    maximum_text: str
    notes: str
    status_label: str


def to_regional_idle_cluster_record_view(item: RegionalIdleClusterRecord) -> RegionalIdleClusterRecordView:
    return RegionalIdleClusterRecordView(
        code_text=truncate(item.code, 80),
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        batch_size_text=str(item.batch_size),
        maximum_text=format(item.maximum, ".2f"),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_regional_idle_cluster_record_views(
    items: list[RegionalIdleClusterRecord],
) -> list[RegionalIdleClusterRecordView]:
    views: list[RegionalIdleClusterRecordView] = []
    for item in items:
        views.append(to_regional_idle_cluster_record_view(item))
    return views


def sum_regional_idle_cluster_record_view(view: RegionalIdleClusterRecordView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_batch_size = int(view.batch_size_text)
    parsed_maximum = float(view.maximum_text)
    return parsed_threshold + float(parsed_batch_size) + parsed_maximum


@dataclass
class RegionalIdleClusterRecordReport:
    """Totals of regional idle cluster records by name."""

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


def build_regional_idle_cluster_record_report(
    title: str,
    items: list[RegionalIdleClusterRecord],
    clock: Clock,
) -> RegionalIdleClusterRecordReport:
    groups: dict[str, list[RegionalIdleClusterRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalIdleClusterRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return RegionalIdleClusterRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalIdleClusterRecordDesk:
    """Moves regional idle cluster records through their life cycle and keeps a journal of what it did."""

    store: RegionalIdleClusterRecordStore
    validator: RegionalIdleClusterRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster record {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalIdleClusterRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalIdleClusterRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_regional_idle_cluster_record_desk(
    store: RegionalIdleClusterRecordStore,
    clock: Clock,
) -> RegionalIdleClusterRecordDesk:
    return RegionalIdleClusterRecordDesk(
        store=store,
        validator=default_regional_idle_cluster_record_validator(),
        clock=clock,
        journal=[],
    )


def merge_regional_idle_cluster_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_idle_cluster_record_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_idle_cluster_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_idle_cluster_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-idle-cluster-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_warehouse_credit_requests_for_record(items: list[WarehouseCreditRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_regional_idle_cluster_records_from_request(
    items: list[WarehouseCreditRequest],
) -> list[RegionalIdleClusterRecord]:
    out: list[RegionalIdleClusterRecord] = []
    for item in items:
        derived = new_regional_idle_cluster_record(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_regional_idle_cluster_record(item: RegionalIdleClusterRecord) -> str:
    return classify_warehouse_credit_request(item.adjusted_total())
