"""Scheduled warehouse credit baselines: the record, its validation rules, stores, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledWarehouseCreditBaselineStatus(StrEnum):
    """Where a scheduled warehouse credit baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledWarehouseCreditBaseline:
    """A scheduled warehouse credit baseline. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    expires_at: int
    discount: float
    dataset_id: str
    amount: float
    threshold: float
    partition: str
    region: str
    row_count: int
    status: ScheduledWarehouseCreditBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledWarehouseCreditBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledWarehouseCreditBaselineStatus) -> bool:
        match self.status:
            case ScheduledWarehouseCreditBaselineStatus.PLANNED:
                match next_:
                    case ScheduledWarehouseCreditBaselineStatus.CANCELLED:
                        return True
                return False
            case ScheduledWarehouseCreditBaselineStatus.SCHEDULED:
                return next_ == ScheduledWarehouseCreditBaselineStatus.IN_PROGRESS
            case ScheduledWarehouseCreditBaselineStatus.IN_PROGRESS:
                match next_:
                    case ScheduledWarehouseCreditBaselineStatus.COMPLETED | ScheduledWarehouseCreditBaselineStatus.CANCELLED:
                        return True
                return False
            case ScheduledWarehouseCreditBaselineStatus.COMPLETED:
                match next_:
                    case ScheduledWarehouseCreditBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledWarehouseCreditBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled warehouse credit baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(self.discount + self.threshold, 2)

    def copy(self) -> ScheduledWarehouseCreditBaseline:
        return ScheduledWarehouseCreditBaseline(
            code=self.code,
            title=self.title,
            notes=self.notes,
            expires_at=self.expires_at,
            discount=self.discount,
            dataset_id=self.dataset_id,
            amount=self.amount,
            threshold=self.threshold,
            partition=self.partition,
            region=self.region,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_warehouse_credit_baseline(code: str, title: str) -> ScheduledWarehouseCreditBaseline:
    """Starts a scheduled warehouse credit baseline in status planned."""
    return ScheduledWarehouseCreditBaseline(
        code=code,
        title=title,
        notes="",
        expires_at=0,
        discount=0.0,
        dataset_id="",
        amount=0.0,
        threshold=0.0,
        partition="",
        region="",
        row_count=0,
        status=ScheduledWarehouseCreditBaselineStatus.PLANNED,
    )


class ScheduledWarehouseCreditBaselineRule(Protocol):
    """A rule a scheduled warehouse credit baseline must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledWarehouseCreditBaseline) -> list[str]: ...


@dataclass
class ScheduledWarehouseCreditBaselineDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledWarehouseCreditBaseline) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledWarehouseCreditBaselineExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledWarehouseCreditBaseline) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledWarehouseCreditBaselineThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledWarehouseCreditBaseline) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledWarehouseCreditBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledWarehouseCreditBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledWarehouseCreditBaselineRequiredNotesRule:
    message: str

    def check(self, item: ScheduledWarehouseCreditBaseline) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledWarehouseCreditBaselineRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduledWarehouseCreditBaseline) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledWarehouseCreditBaselineValidator:
    """Runs every rule of a scheduled warehouse credit baseline."""

    rules: list[ScheduledWarehouseCreditBaselineRule]

    def validate(self, item: ScheduledWarehouseCreditBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledWarehouseCreditBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledWarehouseCreditBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_warehouse_credit_baseline_validator() -> ScheduledWarehouseCreditBaselineValidator:
    return ScheduledWarehouseCreditBaselineValidator(
        rules=[ScheduledWarehouseCreditBaselineDiscountRangeRule(min=5.1, max=4327.1), ScheduledWarehouseCreditBaselineExpiresAtRangeRule(min=120, max=255), ScheduledWarehouseCreditBaselineThresholdRangeRule(min=9.3, max=2611.4), ScheduledWarehouseCreditBaselineCodePrefixRule(prefix="REF"), ScheduledWarehouseCreditBaselineRequiredNotesRule(message="scheduled warehouse credit baseline needs a value"), ScheduledWarehouseCreditBaselineRequiredDatasetIdRule(message="scheduled warehouse credit baseline needs a value")],
    )


class ScheduledWarehouseCreditBaselineStore(Protocol):
    """Keeps scheduled warehouse credit baselines by code."""

    def find(self, code: str) -> ScheduledWarehouseCreditBaseline | None: ...

    def save(self, item: ScheduledWarehouseCreditBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledWarehouseCreditBaseline]: ...


@dataclass
class MemoryScheduledWarehouseCreditBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledWarehouseCreditBaseline]
    order: list[str]

    def find(self, code: str) -> ScheduledWarehouseCreditBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledWarehouseCreditBaseline) -> None:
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

    def list(self) -> list[ScheduledWarehouseCreditBaseline]:
        out: list[ScheduledWarehouseCreditBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_warehouse_credit_baseline_store() -> ScheduledWarehouseCreditBaselineStore:
    return MemoryScheduledWarehouseCreditBaselineStore(items={}, order=[])


@dataclass
class CachedScheduledWarehouseCreditBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledWarehouseCreditBaselineStore
    entries: dict[str, ScheduledWarehouseCreditBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledWarehouseCreditBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledWarehouseCreditBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledWarehouseCreditBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledWarehouseCreditBaseline]:
        return self.inner.list()


def new_cached_scheduled_warehouse_credit_baseline_store(
    inner: MemoryScheduledWarehouseCreditBaselineStore,
    ttl: int,
    clock: Clock,
) -> ScheduledWarehouseCreditBaselineStore:
    return CachedScheduledWarehouseCreditBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledWarehouseCreditBaselineQuery:
    """Selects scheduled warehouse credit baselines. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledWarehouseCreditBaseline) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledWarehouseCreditBaseline]) -> list[ScheduledWarehouseCreditBaseline]:
        matched: list[ScheduledWarehouseCreditBaseline] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_warehouse_credit_baselines(
    store: ScheduledWarehouseCreditBaselineStore,
    query: ScheduledWarehouseCreditBaselineQuery,
) -> list[ScheduledWarehouseCreditBaseline]:
    return query.apply(store.list())


@dataclass
class ScheduledWarehouseCreditBaselineReport:
    """Totals of scheduled warehouse credit baselines by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_scheduled_warehouse_credit_baseline_report(
    title: str,
    items: list[ScheduledWarehouseCreditBaseline],
    clock: Clock,
) -> ScheduledWarehouseCreditBaselineReport:
    groups: dict[str, list[ScheduledWarehouseCreditBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledWarehouseCreditBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ScheduledWarehouseCreditBaselineReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


@dataclass
class ScheduledWarehouseCreditBaselineManager:
    """Moves scheduled warehouse credit baselines through their life cycle and keeps a journal of what it did."""

    store: ScheduledWarehouseCreditBaselineStore
    validator: ScheduledWarehouseCreditBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled warehouse credit baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledWarehouseCreditBaselineStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled warehouse credit baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledWarehouseCreditBaselineStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_warehouse_credit_baseline_manager(
    store: ScheduledWarehouseCreditBaselineStore,
    clock: Clock,
) -> ScheduledWarehouseCreditBaselineManager:
    return ScheduledWarehouseCreditBaselineManager(
        store=store,
        validator=default_scheduled_warehouse_credit_baseline_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_warehouse_credit_baseline_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_scheduled_warehouse_credit_baseline(score: float) -> str:
    """Names the band a scheduled warehouse credit baseline score falls in."""
    if score < 10.7:
        return "ok"
    if score < 25.5:
        return "high"
    if score < 26.4:
        return "critical"
    if score < 27.8:
        return "elevated"
    return "watch"
