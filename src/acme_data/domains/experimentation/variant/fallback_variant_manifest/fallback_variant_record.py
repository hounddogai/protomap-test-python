"""Fallback variant records: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackVariantRecordStatus(StrEnum):
    """Where a fallback variant record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackVariantRecord:
    """A fallback variant record as the variant team keeps it."""

    code: str
    label: str
    amount: float
    quantity: int
    model_id: str
    source: str
    duration_minutes: int
    active: bool
    owner_team: str
    bytes_scanned: int
    status: FallbackVariantRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackVariantRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackVariantRecordStatus) -> bool:
        match self.status:
            case FallbackVariantRecordStatus.IDLE:
                return next_ == FallbackVariantRecordStatus.READY
            case FallbackVariantRecordStatus.WARMING:
                match next_:
                    case FallbackVariantRecordStatus.STOPPED:
                        return True
                return False
            case FallbackVariantRecordStatus.READY:
                match next_:
                    case FallbackVariantRecordStatus.STOPPED:
                        return True
                return False
            case FallbackVariantRecordStatus.DRAINING:
                match next_:
                    case FallbackVariantRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackVariantRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback variant record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback variant record'} {self.code}"

    def effective_total(self) -> float:
        return round(self.amount - float(self.quantity), 2)

    def copy(self) -> FallbackVariantRecord:
        return FallbackVariantRecord(
            code=self.code,
            label=self.label,
            amount=self.amount,
            quantity=self.quantity,
            model_id=self.model_id,
            source=self.source,
            duration_minutes=self.duration_minutes,
            active=self.active,
            owner_team=self.owner_team,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_variant_record(code: str, label: str) -> FallbackVariantRecord:
    """Starts a fallback variant record in status idle."""
    return FallbackVariantRecord(
        code=code,
        label=label,
        amount=0.0,
        quantity=0,
        model_id="",
        source="",
        duration_minutes=0,
        active=False,
        owner_team="",
        bytes_scanned=0,
        status=FallbackVariantRecordStatus.IDLE,
    )


class FallbackVariantRecordRule(Protocol):
    """A rule a fallback variant record must pass. Check returns its problems, or none."""

    def check(self, item: FallbackVariantRecord) -> list[str]: ...


@dataclass
class FallbackVariantRecordQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackVariantRecord) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class FallbackVariantRecordAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: FallbackVariantRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is blocked"]
        return []


@dataclass
class FallbackVariantRecordRequiredLabelRule:
    message: str

    def check(self, item: FallbackVariantRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackVariantRecordActiveGuardRule:
    limit: float

    def check(self, item: FallbackVariantRecord) -> list[str]:
        if item.active and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while active"]
        return []


@dataclass
class FallbackVariantRecordValidator:
    """Runs every rule of a fallback variant record."""

    rules: list[FallbackVariantRecordRule]

    def validate(self, item: FallbackVariantRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackVariantRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackVariantRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_variant_record_validator() -> FallbackVariantRecordValidator:
    return FallbackVariantRecordValidator(
        rules=[FallbackVariantRecordQuantityRangeRule(min=64, max=3600), FallbackVariantRecordAllowedOwnerTeamRule(allowed=["seasonal", "primary", "default"]), FallbackVariantRecordRequiredLabelRule(message="fallback variant record needs an entry"), FallbackVariantRecordActiveGuardRule(limit=3.4)],
    )


class FallbackVariantRecordStore(Protocol):
    """Keeps fallback variant records by code."""

    def find(self, code: str) -> FallbackVariantRecord | None: ...

    def save(self, item: FallbackVariantRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackVariantRecord]: ...


@dataclass
class MemoryFallbackVariantRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackVariantRecord]
    order: list[str]

    def find(self, code: str) -> FallbackVariantRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackVariantRecord) -> None:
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

    def list(self) -> list[FallbackVariantRecord]:
        out: list[FallbackVariantRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_variant_record_store() -> FallbackVariantRecordStore:
    return MemoryFallbackVariantRecordStore(items={}, order=[])


@dataclass
class CachedFallbackVariantRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackVariantRecordStore
    entries: dict[str, FallbackVariantRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackVariantRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackVariantRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackVariantRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackVariantRecord]:
        return self.inner.list()


def new_cached_fallback_variant_record_store(
    inner: MemoryFallbackVariantRecordStore,
    ttl: int,
    clock: Clock,
) -> FallbackVariantRecordStore:
    return CachedFallbackVariantRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackVariantRecordQuery:
    """Selects fallback variant records. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackVariantRecord) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackVariantRecord]) -> list[FallbackVariantRecord]:
        matched: list[FallbackVariantRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_variant_records(
    store: FallbackVariantRecordStore,
    query: FallbackVariantRecordQuery,
) -> list[FallbackVariantRecord]:
    return query.apply(store.list())


@dataclass
class FallbackVariantRecordView:
    """How screens and exports show a fallback variant record."""

    code: str
    label_text: str
    amount: str
    quantity_text: str
    model_id: str
    source_text: str
    duration_minutes_text: str
    active_text: str
    owner_team: str
    bytes_scanned_text: str
    status_label: str


def to_fallback_variant_record_view(item: FallbackVariantRecord) -> FallbackVariantRecordView:
    return FallbackVariantRecordView(
        code=item.code,
        label_text=truncate(item.label, 40),
        amount=format(item.amount, ".2f"),
        quantity_text=str(item.quantity),
        model_id=truncate(item.model_id, 80),
        source_text=item.source,
        duration_minutes_text=str(item.duration_minutes),
        active_text=f"{item.active}",
        owner_team=item.owner_team,
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_variant_record_views(items: list[FallbackVariantRecord]) -> list[FallbackVariantRecordView]:
    views: list[FallbackVariantRecordView] = []
    for item in items:
        views.append(to_fallback_variant_record_view(item))
    return views


def sum_fallback_variant_record_view(view: FallbackVariantRecordView) -> float:
    parsed_amount = float(view.amount)
    parsed_quantity = int(view.quantity_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_amount + float(parsed_quantity) + float(parsed_duration_minutes)


@dataclass
class FallbackVariantRecordReport:
    """Totals of fallback variant records by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_fallback_variant_record_report(
    title: str,
    items: list[FallbackVariantRecord],
    clock: Clock,
) -> FallbackVariantRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackVariantRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackVariantRecordCoordinator:
    """Moves fallback variant records through their life cycle and keeps a journal of what it did."""

    store: FallbackVariantRecordStore
    validator: FallbackVariantRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback variant record {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackVariantRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback variant record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackVariantRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_fallback_variant_record_coordinator(
    store: FallbackVariantRecordStore,
    clock: Clock,
) -> FallbackVariantRecordCoordinator:
    return FallbackVariantRecordCoordinator(
        store=store,
        validator=default_fallback_variant_record_validator(),
        clock=clock,
        journal=[],
    )


def normalize_fallback_variant_record_code(code: str) -> str:
    """Puts a fallback variant record code in its canonical FVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVR-"):
        return clean
    return f"FVR-{clean.replace(' ', '-')}"


def fallback_variant_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_variant_record(score: float) -> str:
    """Names the band a fallback variant record score falls in."""
    if score < 3.2:
        return "elevated"
    if score < 38.2:
        return "medium"
    if score < 59.6:
        return "critical"
    if score < 64.3:
        return "low"
    return "watch"


def fallback_variant_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92975.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92975.0:
            break
        spent += amount
        accepted += 1
    return accepted
