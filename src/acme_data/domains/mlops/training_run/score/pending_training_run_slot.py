"""Pending training run slots: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.slot.batched_training_run_rule import BatchedTrainingRunRule
from acme_data.domains.mlops.training_run.slot.default_training_run_preference import (
    classify_default_training_run_preference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingTrainingRunSlotStatus(StrEnum):
    """Where a pending training run slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingTrainingRunSlot:
    """The record of a pending training run slot and its current status."""

    code: str
    name: str
    watermark: int
    region: str
    locale: str
    ends_at: int
    tags: list[str]
    floor_value: float
    minimum: float
    discount: float
    status: PendingTrainingRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTrainingRunSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingTrainingRunSlotStatus) -> bool:
        match self.status:
            case PendingTrainingRunSlotStatus.DRAFT:
                match next_:
                    case PendingTrainingRunSlotStatus.SUSPENDED | PendingTrainingRunSlotStatus.CLOSED:
                        return True
                return False
            case PendingTrainingRunSlotStatus.PENDING:
                match next_:
                    case PendingTrainingRunSlotStatus.ACTIVE:
                        return True
                return False
            case PendingTrainingRunSlotStatus.ACTIVE:
                return next_ == PendingTrainingRunSlotStatus.SUSPENDED or next_ == PendingTrainingRunSlotStatus.CLOSED
            case PendingTrainingRunSlotStatus.SUSPENDED:
                match next_:
                    case PendingTrainingRunSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingTrainingRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending training run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'pending training run slot'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.minimum - float(self.watermark), 2)

    def copy(self) -> PendingTrainingRunSlot:
        return PendingTrainingRunSlot(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            region=self.region,
            locale=self.locale,
            ends_at=self.ends_at,
            tags=self.tags,
            floor_value=self.floor_value,
            minimum=self.minimum,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_training_run_slot(code: str, name: str) -> PendingTrainingRunSlot:
    """Starts a pending training run slot in status draft."""
    return PendingTrainingRunSlot(
        code=code,
        name=name,
        watermark=0,
        region="",
        locale="",
        ends_at=0,
        tags=[],
        floor_value=0.0,
        minimum=0.0,
        discount=0.0,
        status=PendingTrainingRunSlotStatus.DRAFT,
    )


class PendingTrainingRunSlotRule(Protocol):
    """A rule a pending training run slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingTrainingRunSlot) -> list[str]: ...


@dataclass
class PendingTrainingRunSlotMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PendingTrainingRunSlot) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class PendingTrainingRunSlotCodePrefixRule:
    prefix: str

    def check(self, item: PendingTrainingRunSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingTrainingRunSlotNameLengthRule:
    max_length: int

    def check(self, item: PendingTrainingRunSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTrainingRunSlotCodeLengthRule:
    max_length: int

    def check(self, item: PendingTrainingRunSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTrainingRunSlotLocaleLengthRule:
    max_length: int

    def check(self, item: PendingTrainingRunSlot) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTrainingRunSlotRequiredNameRule:
    message: str

    def check(self, item: PendingTrainingRunSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTrainingRunSlotValidator:
    """Runs every rule of a pending training run slot."""

    rules: list[PendingTrainingRunSlotRule]

    def validate(self, item: PendingTrainingRunSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingTrainingRunSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTrainingRunSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_training_run_slot_validator() -> PendingTrainingRunSlotValidator:
    return PendingTrainingRunSlotValidator(
        rules=[PendingTrainingRunSlotMinimumRangeRule(min=0.2, max=938.1), PendingTrainingRunSlotCodePrefixRule(prefix="X"), PendingTrainingRunSlotNameLengthRule(max_length=80), PendingTrainingRunSlotCodeLengthRule(max_length=120), PendingTrainingRunSlotLocaleLengthRule(max_length=86400), PendingTrainingRunSlotRequiredNameRule(message="pending training run slot needs a value")],
    )


class PendingTrainingRunSlotStore(Protocol):
    """Keeps pending training run slots by code."""

    def find(self, code: str) -> PendingTrainingRunSlot | None: ...

    def save(self, item: PendingTrainingRunSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTrainingRunSlot]: ...


@dataclass
class MemoryPendingTrainingRunSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTrainingRunSlot]
    order: list[str]

    def find(self, code: str) -> PendingTrainingRunSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTrainingRunSlot) -> None:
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

    def list(self) -> list[PendingTrainingRunSlot]:
        out: list[PendingTrainingRunSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_training_run_slot_store() -> PendingTrainingRunSlotStore:
    return MemoryPendingTrainingRunSlotStore(items={}, order=[])


@dataclass
class CachedPendingTrainingRunSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTrainingRunSlotStore
    entries: dict[str, PendingTrainingRunSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTrainingRunSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTrainingRunSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTrainingRunSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTrainingRunSlot]:
        return self.inner.list()


def new_cached_pending_training_run_slot_store(
    inner: MemoryPendingTrainingRunSlotStore,
    ttl: int,
    clock: Clock,
) -> PendingTrainingRunSlotStore:
    return CachedPendingTrainingRunSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingTrainingRunSlotQuery:
    """Selects pending training run slots. Empty fields match all."""

    region: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTrainingRunSlot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTrainingRunSlot]) -> list[PendingTrainingRunSlot]:
        matched: list[PendingTrainingRunSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_training_run_slots(
    store: PendingTrainingRunSlotStore,
    query: PendingTrainingRunSlotQuery,
) -> list[PendingTrainingRunSlot]:
    return query.apply(store.list())


@dataclass
class PendingTrainingRunSlotView:
    """How screens and exports show a pending training run slot."""

    code: str
    name: str
    watermark_text: str
    region_text: str
    locale: str
    ends_at: str
    floor_value: str
    minimum_text: str
    discount: str
    status_label: str


def to_pending_training_run_slot_view(item: PendingTrainingRunSlot) -> PendingTrainingRunSlotView:
    return PendingTrainingRunSlotView(
        code=item.code,
        name=item.name,
        watermark_text=str(item.watermark),
        region_text=item.region,
        locale=item.locale,
        ends_at=str(item.ends_at),
        floor_value=format(item.floor_value, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_training_run_slot_views(items: list[PendingTrainingRunSlot]) -> list[PendingTrainingRunSlotView]:
    views: list[PendingTrainingRunSlotView] = []
    for item in items:
        views.append(to_pending_training_run_slot_view(item))
    return views


def sum_pending_training_run_slot_view(view: PendingTrainingRunSlotView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_ends_at = int(view.ends_at)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_watermark) + float(parsed_ends_at) + parsed_floor_value


@dataclass
class PendingTrainingRunSlotReport:
    """Totals of pending training run slots by region."""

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


def build_pending_training_run_slot_report(
    title: str,
    items: list[PendingTrainingRunSlot],
    clock: Clock,
) -> PendingTrainingRunSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingTrainingRunSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingTrainingRunSlotCoordinator:
    """Moves pending training run slots through their life cycle and keeps a journal of what it did."""

    store: PendingTrainingRunSlotStore
    validator: PendingTrainingRunSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingTrainingRunSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingTrainingRunSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_training_run_slot_coordinator(
    store: PendingTrainingRunSlotStore,
    clock: Clock,
) -> PendingTrainingRunSlotCoordinator:
    return PendingTrainingRunSlotCoordinator(
        store=store,
        validator=default_pending_training_run_slot_validator(),
        clock=clock,
        journal=[],
    )


def normalize_pending_training_run_slot_code(code: str) -> str:
    """Puts a pending training run slot code in its canonical PTRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PTRS-"):
        return clean
    return f"PTRS-{clean.replace(' ', '-')}"


def classify_pending_training_run_slot(score: float) -> str:
    """Names the band a pending training run slot score falls in."""
    if score < 4.9:
        return "medium"
    if score < 32.5:
        return "high"
    if score < 55.0:
        return "ok"
    if score < 90.1:
        return "low"
    return "critical"


def probe_pending_training_run_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-training-run-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_training_run_rules_for_slot(items: list[BatchedTrainingRunRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_pending_training_run_slots_from_rule(
    items: list[BatchedTrainingRunRule],
) -> list[PendingTrainingRunSlot]:
    out: list[PendingTrainingRunSlot] = []
    for item in items:
        derived = new_pending_training_run_slot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_pending_training_run_slot(item: PendingTrainingRunSlot) -> str:
    return classify_default_training_run_preference(item.weighted_value())
