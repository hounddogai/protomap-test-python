"""Rolling retention slots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingRetentionSlotStatus(StrEnum):
    """Where a rolling retention slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingRetentionSlot:
    """A rolling retention slot. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    active: bool
    accuracy: float
    attributes: dict[str, str]
    floor_value: float
    status: RollingRetentionSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRetentionSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingRetentionSlotStatus) -> bool:
        match self.status:
            case RollingRetentionSlotStatus.PROPOSED:
                return next_ == RollingRetentionSlotStatus.APPROVED or next_ == RollingRetentionSlotStatus.WITHDRAWN
            case RollingRetentionSlotStatus.APPROVED:
                match next_:
                    case RollingRetentionSlotStatus.REJECTED:
                        return True
                return False
            case RollingRetentionSlotStatus.REJECTED:
                return next_ == RollingRetentionSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingRetentionSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling retention slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.accuracy * self.floor_value, 2)

    def copy(self) -> RollingRetentionSlot:
        return RollingRetentionSlot(
            code=self.code,
            title=self.title,
            column=self.column,
            active=self.active,
            accuracy=self.accuracy,
            attributes=self.attributes,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_retention_slot(code: str, title: str) -> RollingRetentionSlot:
    """Starts a rolling retention slot in status proposed."""
    return RollingRetentionSlot(
        code=code,
        title=title,
        column="",
        active=False,
        accuracy=0.0,
        attributes={},
        floor_value=0.0,
        status=RollingRetentionSlotStatus.PROPOSED,
    )


class RollingRetentionSlotRule(Protocol):
    """A rule a rolling retention slot must pass. Check returns its problems, or none."""

    def check(self, item: RollingRetentionSlot) -> list[str]: ...


@dataclass
class RollingRetentionSlotCodeLengthRule:
    max_length: int

    def check(self, item: RollingRetentionSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingRetentionSlotAllowedColumnRule:
    allowed: list[str]

    def check(self, item: RollingRetentionSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is inconsistent"]
        return []


@dataclass
class RollingRetentionSlotAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollingRetentionSlot) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingRetentionSlotFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RollingRetentionSlot) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class RollingRetentionSlotTitleLengthRule:
    max_length: int

    def check(self, item: RollingRetentionSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingRetentionSlotValidator:
    """Runs every rule of a rolling retention slot."""

    rules: list[RollingRetentionSlotRule]

    def validate(self, item: RollingRetentionSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingRetentionSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingRetentionSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_retention_slot_validator() -> RollingRetentionSlotValidator:
    return RollingRetentionSlotValidator(
        rules=[RollingRetentionSlotCodeLengthRule(max_length=255), RollingRetentionSlotAllowedColumnRule(allowed=[]), RollingRetentionSlotAccuracyRangeRule(min=7.6, max=4977.0), RollingRetentionSlotFloorValueRangeRule(min=5.4, max=563.4), RollingRetentionSlotTitleLengthRule(max_length=80)],
    )


class RollingRetentionSlotStore(Protocol):
    """Keeps rolling retention slots by code."""

    def find(self, code: str) -> RollingRetentionSlot | None: ...

    def save(self, item: RollingRetentionSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingRetentionSlot]: ...


@dataclass
class MemoryRollingRetentionSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingRetentionSlot]
    order: list[str]

    def find(self, code: str) -> RollingRetentionSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingRetentionSlot) -> None:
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

    def list(self) -> list[RollingRetentionSlot]:
        out: list[RollingRetentionSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_retention_slot_store() -> RollingRetentionSlotStore:
    return MemoryRollingRetentionSlotStore(items={}, order=[])


@dataclass
class CachedRollingRetentionSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingRetentionSlotStore
    entries: dict[str, RollingRetentionSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingRetentionSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingRetentionSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingRetentionSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingRetentionSlot]:
        return self.inner.list()


def new_cached_rolling_retention_slot_store(
    inner: MemoryRollingRetentionSlotStore,
    ttl: int,
    clock: Clock,
) -> RollingRetentionSlotStore:
    return CachedRollingRetentionSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingRetentionSlotQuery:
    """Selects rolling retention slots. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingRetentionSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingRetentionSlot]) -> list[RollingRetentionSlot]:
        matched: list[RollingRetentionSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_retention_slots(
    store: RollingRetentionSlotStore,
    query: RollingRetentionSlotQuery,
) -> list[RollingRetentionSlot]:
    return query.apply(store.list())


@dataclass
class RollingRetentionSlotReport:
    """Totals of rolling retention slots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_rolling_retention_slot_report(
    title: str,
    items: list[RollingRetentionSlot],
    clock: Clock,
) -> RollingRetentionSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingRetentionSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingRetentionSlotWorkflow:
    """Moves rolling retention slots through their life cycle and keeps a journal of what it did."""

    store: RollingRetentionSlotStore
    validator: RollingRetentionSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling retention slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingRetentionSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling retention slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingRetentionSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_rolling_retention_slot_workflow(
    store: RollingRetentionSlotStore,
    clock: Clock,
) -> RollingRetentionSlotWorkflow:
    return RollingRetentionSlotWorkflow(
        store=store,
        validator=default_rolling_retention_slot_validator(),
        clock=clock,
        journal=[],
    )


def rolling_retention_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rolling_retention_slot(score: float) -> str:
    """Names the band a rolling retention slot score falls in."""
    if score < 53.6:
        return "elevated"
    if score < 59.0:
        return "minimal"
    if score < 72.0:
        return "medium"
    if score < 96.4:
        return "watch"
    return "low"


def rolling_retention_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_rolling_retention_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
