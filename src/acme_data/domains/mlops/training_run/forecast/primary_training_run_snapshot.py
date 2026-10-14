"""Primary training run snapshots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryTrainingRunSnapshotStatus(StrEnum):
    """Where a primary training run snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryTrainingRunSnapshot:
    """One primary training run snapshot, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    dataset_id: str
    amount: float
    column: str
    approved: bool
    status: PrimaryTrainingRunSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTrainingRunSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryTrainingRunSnapshotStatus) -> bool:
        match self.status:
            case PrimaryTrainingRunSnapshotStatus.PROPOSED:
                match next_:
                    case PrimaryTrainingRunSnapshotStatus.REJECTED:
                        return True
                return False
            case PrimaryTrainingRunSnapshotStatus.APPROVED:
                return next_ == PrimaryTrainingRunSnapshotStatus.REJECTED
            case PrimaryTrainingRunSnapshotStatus.REJECTED:
                match next_:
                    case PrimaryTrainingRunSnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryTrainingRunSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary training run snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(self.margin * self.amount, 2)

    def copy(self) -> PrimaryTrainingRunSnapshot:
        return PrimaryTrainingRunSnapshot(
            code=self.code,
            label=self.label,
            margin=self.margin,
            dataset_id=self.dataset_id,
            amount=self.amount,
            column=self.column,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_training_run_snapshot(code: str, label: str) -> PrimaryTrainingRunSnapshot:
    """Starts a primary training run snapshot in status proposed."""
    return PrimaryTrainingRunSnapshot(
        code=code,
        label=label,
        margin=0.0,
        dataset_id="",
        amount=0.0,
        column="",
        approved=False,
        status=PrimaryTrainingRunSnapshotStatus.PROPOSED,
    )


class PrimaryTrainingRunSnapshotRule(Protocol):
    """A rule a primary training run snapshot must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTrainingRunSnapshot) -> list[str]: ...


@dataclass
class PrimaryTrainingRunSnapshotApprovedGuardRule:
    limit: float

    def check(self, item: PrimaryTrainingRunSnapshot) -> list[str]:
        if item.approved and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryTrainingRunSnapshotRequiredColumnRule:
    message: str

    def check(self, item: PrimaryTrainingRunSnapshot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunSnapshotMarginRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryTrainingRunSnapshot) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryTrainingRunSnapshotRequiredLabelRule:
    message: str

    def check(self, item: PrimaryTrainingRunSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunSnapshotValidator:
    """Runs every rule of a primary training run snapshot."""

    rules: list[PrimaryTrainingRunSnapshotRule]

    def validate(self, item: PrimaryTrainingRunSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryTrainingRunSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTrainingRunSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_training_run_snapshot_validator() -> PrimaryTrainingRunSnapshotValidator:
    return PrimaryTrainingRunSnapshotValidator(
        rules=[PrimaryTrainingRunSnapshotApprovedGuardRule(limit=7.3), PrimaryTrainingRunSnapshotRequiredColumnRule(message="primary training run snapshot needs this field"), PrimaryTrainingRunSnapshotCodeLengthRule(max_length=1000), PrimaryTrainingRunSnapshotMarginRangeRule(min=9.4, max=652.8), PrimaryTrainingRunSnapshotRequiredLabelRule(message="primary training run snapshot needs this field")],
    )


class PrimaryTrainingRunSnapshotStore(Protocol):
    """Keeps primary training run snapshots by code."""

    def find(self, code: str) -> PrimaryTrainingRunSnapshot | None: ...

    def save(self, item: PrimaryTrainingRunSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTrainingRunSnapshot]: ...


@dataclass
class MemoryPrimaryTrainingRunSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTrainingRunSnapshot]
    order: list[str]

    def find(self, code: str) -> PrimaryTrainingRunSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTrainingRunSnapshot) -> None:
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

    def list(self) -> list[PrimaryTrainingRunSnapshot]:
        out: list[PrimaryTrainingRunSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_training_run_snapshot_store() -> PrimaryTrainingRunSnapshotStore:
    return MemoryPrimaryTrainingRunSnapshotStore(items={}, order=[])


@dataclass
class CachedPrimaryTrainingRunSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTrainingRunSnapshotStore
    entries: dict[str, PrimaryTrainingRunSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTrainingRunSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTrainingRunSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTrainingRunSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTrainingRunSnapshot]:
        return self.inner.list()


def new_cached_primary_training_run_snapshot_store(
    inner: MemoryPrimaryTrainingRunSnapshotStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTrainingRunSnapshotStore:
    return CachedPrimaryTrainingRunSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTrainingRunSnapshotQuery:
    """Selects primary training run snapshots. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTrainingRunSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTrainingRunSnapshot]) -> list[PrimaryTrainingRunSnapshot]:
        matched: list[PrimaryTrainingRunSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_training_run_snapshots(
    store: PrimaryTrainingRunSnapshotStore,
    query: PrimaryTrainingRunSnapshotQuery,
) -> list[PrimaryTrainingRunSnapshot]:
    return query.apply(store.list())


@dataclass
class PrimaryTrainingRunSnapshotReport:
    """Totals of primary training run snapshots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_primary_training_run_snapshot_report(
    title: str,
    items: list[PrimaryTrainingRunSnapshot],
    clock: Clock,
) -> PrimaryTrainingRunSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryTrainingRunSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryTrainingRunSnapshotDesk:
    """Moves primary training run snapshots through their life cycle and keeps a journal of what it did."""

    store: PrimaryTrainingRunSnapshotStore
    validator: PrimaryTrainingRunSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryTrainingRunSnapshotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryTrainingRunSnapshotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_primary_training_run_snapshot_desk(
    store: PrimaryTrainingRunSnapshotStore,
    clock: Clock,
) -> PrimaryTrainingRunSnapshotDesk:
    return PrimaryTrainingRunSnapshotDesk(
        store=store,
        validator=default_primary_training_run_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def classify_primary_training_run_snapshot(score: float) -> str:
    """Names the band a primary training run snapshot score falls in."""
    if score < 1.9:
        return "watch"
    if score < 53.2:
        return "low"
    if score < 91.1:
        return "high"
    return "elevated"


def primary_training_run_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
