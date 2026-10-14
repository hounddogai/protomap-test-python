"""Primary exposure snapshots: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.quota.guardrail_exception import classify_guardrail_exception
from acme_data.domains.experimentation.guardrail.quota.pending_guardrail_snapshot import PendingGuardrailSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryExposureSnapshotStatus(StrEnum):
    """Where a primary exposure snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryExposureSnapshot:
    """A primary exposure snapshot. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    unit: str
    amount: float
    rate: float
    status: PrimaryExposureSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExposureSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExposureSnapshotStatus) -> bool:
        match self.status:
            case PrimaryExposureSnapshotStatus.PLANNED:
                match next_:
                    case PrimaryExposureSnapshotStatus.SCHEDULED | PrimaryExposureSnapshotStatus.COMPLETED:
                        return True
                return False
            case PrimaryExposureSnapshotStatus.SCHEDULED:
                return next_ == PrimaryExposureSnapshotStatus.IN_PROGRESS or next_ == PrimaryExposureSnapshotStatus.COMPLETED
            case PrimaryExposureSnapshotStatus.IN_PROGRESS:
                return next_ == PrimaryExposureSnapshotStatus.CANCELLED
            case PrimaryExposureSnapshotStatus.COMPLETED:
                match next_:
                    case PrimaryExposureSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExposureSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary exposure snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.ceiling - self.rate, 2)

    def copy(self) -> PrimaryExposureSnapshot:
        return PrimaryExposureSnapshot(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            unit=self.unit,
            amount=self.amount,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_exposure_snapshot(code: str, name: str) -> PrimaryExposureSnapshot:
    """Starts a primary exposure snapshot in status planned."""
    return PrimaryExposureSnapshot(
        code=code,
        name=name,
        ceiling=0.0,
        unit="",
        amount=0.0,
        rate=0.0,
        status=PrimaryExposureSnapshotStatus.PLANNED,
    )


class PrimaryExposureSnapshotRule(Protocol):
    """A rule a primary exposure snapshot must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExposureSnapshot) -> list[str]: ...


@dataclass
class PrimaryExposureSnapshotRequiredUnitRule:
    message: str

    def check(self, item: PrimaryExposureSnapshot) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExposureSnapshotRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryExposureSnapshot) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryExposureSnapshotUnitLengthRule:
    max_length: int

    def check(self, item: PrimaryExposureSnapshot) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExposureSnapshotRequiredNameRule:
    message: str

    def check(self, item: PrimaryExposureSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExposureSnapshotRequiredCodeRule:
    message: str

    def check(self, item: PrimaryExposureSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExposureSnapshotAllowedNameRule:
    allowed: list[str]

    def check(self, item: PrimaryExposureSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class PrimaryExposureSnapshotValidator:
    """Runs every rule of a primary exposure snapshot."""

    rules: list[PrimaryExposureSnapshotRule]

    def validate(self, item: PrimaryExposureSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryExposureSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExposureSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_exposure_snapshot_validator() -> PrimaryExposureSnapshotValidator:
    return PrimaryExposureSnapshotValidator(
        rules=[PrimaryExposureSnapshotRequiredUnitRule(message="primary exposure snapshot needs a value"), PrimaryExposureSnapshotRateRangeRule(min=6.0, max=1285.6), PrimaryExposureSnapshotUnitLengthRule(max_length=64), PrimaryExposureSnapshotRequiredNameRule(message="primary exposure snapshot needs a value"), PrimaryExposureSnapshotRequiredCodeRule(message="primary exposure snapshot needs a value"), PrimaryExposureSnapshotAllowedNameRule(allowed=["weighted", "seasonal", "batched"])],
    )


class PrimaryExposureSnapshotStore(Protocol):
    """Keeps primary exposure snapshots by code."""

    def find(self, code: str) -> PrimaryExposureSnapshot | None: ...

    def save(self, item: PrimaryExposureSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExposureSnapshot]: ...


@dataclass
class MemoryPrimaryExposureSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExposureSnapshot]
    order: list[str]

    def find(self, code: str) -> PrimaryExposureSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExposureSnapshot) -> None:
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

    def list(self) -> list[PrimaryExposureSnapshot]:
        out: list[PrimaryExposureSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_exposure_snapshot_store() -> PrimaryExposureSnapshotStore:
    return MemoryPrimaryExposureSnapshotStore(items={}, order=[])


@dataclass
class CachedPrimaryExposureSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExposureSnapshotStore
    entries: dict[str, PrimaryExposureSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExposureSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExposureSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExposureSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExposureSnapshot]:
        return self.inner.list()


def new_cached_primary_exposure_snapshot_store(
    inner: MemoryPrimaryExposureSnapshotStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExposureSnapshotStore:
    return CachedPrimaryExposureSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExposureSnapshotQuery:
    """Selects primary exposure snapshots. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExposureSnapshot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExposureSnapshot]) -> list[PrimaryExposureSnapshot]:
        matched: list[PrimaryExposureSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_exposure_snapshots(
    store: PrimaryExposureSnapshotStore,
    query: PrimaryExposureSnapshotQuery,
) -> list[PrimaryExposureSnapshot]:
    return query.apply(store.list())


@dataclass
class PrimaryExposureSnapshotView:
    """How screens and exports show a primary exposure snapshot."""

    code: str
    name: str
    ceiling: str
    unit_text: str
    amount: str
    rate: str
    status_label: str


def to_primary_exposure_snapshot_view(item: PrimaryExposureSnapshot) -> PrimaryExposureSnapshotView:
    return PrimaryExposureSnapshotView(
        code=truncate(item.code, 120),
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        unit_text=item.unit,
        amount=format(item.amount, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_exposure_snapshot_views(items: list[PrimaryExposureSnapshot]) -> list[PrimaryExposureSnapshotView]:
    views: list[PrimaryExposureSnapshotView] = []
    for item in items:
        views.append(to_primary_exposure_snapshot_view(item))
    return views


def sum_primary_exposure_snapshot_view(view: PrimaryExposureSnapshotView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_amount = float(view.amount)
    parsed_rate = float(view.rate)
    return parsed_ceiling + parsed_amount + parsed_rate


@dataclass
class PrimaryExposureSnapshotReport:
    """Totals of primary exposure snapshots by unit."""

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


def build_primary_exposure_snapshot_report(
    title: str,
    items: list[PrimaryExposureSnapshot],
    clock: Clock,
) -> PrimaryExposureSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryExposureSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryExposureSnapshotDesk:
    """Moves primary exposure snapshots through their life cycle and keeps a journal of what it did."""

    store: PrimaryExposureSnapshotStore
    validator: PrimaryExposureSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary exposure snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryExposureSnapshotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary exposure snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryExposureSnapshotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_primary_exposure_snapshot_desk(
    store: PrimaryExposureSnapshotStore,
    clock: Clock,
) -> PrimaryExposureSnapshotDesk:
    return PrimaryExposureSnapshotDesk(
        store=store,
        validator=default_primary_exposure_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def primary_exposure_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_primary_exposure_snapshot_code(code: str) -> str:
    """Puts a primary exposure snapshot code in its canonical PES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PES-"):
        return clean
    return f"PES-{clean.replace(' ', '-')}"


def primary_exposure_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37955.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37955.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_guardrail_snapshots_for_snapshot(items: list[PendingGuardrailSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_primary_exposure_snapshots_from_snapshot(
    items: list[PendingGuardrailSnapshot],
) -> list[PrimaryExposureSnapshot]:
    out: list[PrimaryExposureSnapshot] = []
    for item in items:
        derived = new_primary_exposure_snapshot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_primary_exposure_snapshot(item: PrimaryExposureSnapshot) -> str:
    return classify_guardrail_exception(item.adjusted_volume())
