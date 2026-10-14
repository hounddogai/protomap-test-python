"""Pending chargeback slots: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingChargebackSlotStatus(StrEnum):
    """Where a pending chargeback slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingChargebackSlot:
    """One pending chargeback slot, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    retries: int
    partition: str
    checksum: str
    revision: int
    external_ref: str
    schema_version: int
    status: PendingChargebackSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingChargebackSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingChargebackSlotStatus) -> bool:
        match self.status:
            case PendingChargebackSlotStatus.PROPOSED:
                return next_ == PendingChargebackSlotStatus.REJECTED
            case PendingChargebackSlotStatus.APPROVED:
                match next_:
                    case PendingChargebackSlotStatus.REJECTED | PendingChargebackSlotStatus.WITHDRAWN:
                        return True
                return False
            case PendingChargebackSlotStatus.REJECTED:
                match next_:
                    case PendingChargebackSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingChargebackSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending chargeback slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.revision) - float(self.version), 2)

    def copy(self) -> PendingChargebackSlot:
        return PendingChargebackSlot(
            code=self.code,
            label=self.label,
            version=self.version,
            retries=self.retries,
            partition=self.partition,
            checksum=self.checksum,
            revision=self.revision,
            external_ref=self.external_ref,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_chargeback_slot(code: str, label: str) -> PendingChargebackSlot:
    """Starts a pending chargeback slot in status proposed."""
    return PendingChargebackSlot(
        code=code,
        label=label,
        version=0,
        retries=0,
        partition="",
        checksum="",
        revision=0,
        external_ref="",
        schema_version=0,
        status=PendingChargebackSlotStatus.PROPOSED,
    )


class PendingChargebackSlotRule(Protocol):
    """A rule a pending chargeback slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingChargebackSlot) -> list[str]: ...


@dataclass
class PendingChargebackSlotPartitionLengthRule:
    max_length: int

    def check(self, item: PendingChargebackSlot) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingChargebackSlotVersionRangeRule:
    min: int
    max: int

    def check(self, item: PendingChargebackSlot) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingChargebackSlotRequiredCodeRule:
    message: str

    def check(self, item: PendingChargebackSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingChargebackSlotLabelLengthRule:
    max_length: int

    def check(self, item: PendingChargebackSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingChargebackSlotRequiredLabelRule:
    message: str

    def check(self, item: PendingChargebackSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingChargebackSlotValidator:
    """Runs every rule of a pending chargeback slot."""

    rules: list[PendingChargebackSlotRule]

    def validate(self, item: PendingChargebackSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingChargebackSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingChargebackSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_chargeback_slot_validator() -> PendingChargebackSlotValidator:
    return PendingChargebackSlotValidator(
        rules=[PendingChargebackSlotPartitionLengthRule(max_length=120), PendingChargebackSlotVersionRangeRule(min=255, max=3600), PendingChargebackSlotRequiredCodeRule(message="pending chargeback slot needs this field"), PendingChargebackSlotLabelLengthRule(max_length=86400), PendingChargebackSlotRequiredLabelRule(message="pending chargeback slot needs a value")],
    )


class PendingChargebackSlotStore(Protocol):
    """Keeps pending chargeback slots by code."""

    def find(self, code: str) -> PendingChargebackSlot | None: ...

    def save(self, item: PendingChargebackSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingChargebackSlot]: ...


@dataclass
class MemoryPendingChargebackSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingChargebackSlot]
    order: list[str]

    def find(self, code: str) -> PendingChargebackSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingChargebackSlot) -> None:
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

    def list(self) -> list[PendingChargebackSlot]:
        out: list[PendingChargebackSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_chargeback_slot_store() -> PendingChargebackSlotStore:
    return MemoryPendingChargebackSlotStore(items={}, order=[])


@dataclass
class CachedPendingChargebackSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingChargebackSlotStore
    entries: dict[str, PendingChargebackSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingChargebackSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingChargebackSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingChargebackSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingChargebackSlot]:
        return self.inner.list()


def new_cached_pending_chargeback_slot_store(
    inner: MemoryPendingChargebackSlotStore,
    ttl: int,
    clock: Clock,
) -> PendingChargebackSlotStore:
    return CachedPendingChargebackSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingChargebackSlotQuery:
    """Selects pending chargeback slots. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingChargebackSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingChargebackSlot]) -> list[PendingChargebackSlot]:
        matched: list[PendingChargebackSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_chargeback_slots(
    store: PendingChargebackSlotStore,
    query: PendingChargebackSlotQuery,
) -> list[PendingChargebackSlot]:
    return query.apply(store.list())


class PendingChargebackSlotModifier(Protocol):
    """One step of the pending chargeback slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingChargebackSlot, value: float) -> float: ...


@dataclass
class FlaggedPendingChargebackSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingChargebackSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingChargebackSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingChargebackSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingChargebackSlotVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: PendingChargebackSlot, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class PendingChargebackSlotEngine:
    """Runs the pending chargeback slot steps in order and keeps a trace of each."""

    steps: list[PendingChargebackSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingChargebackSlot) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingChargebackSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_chargeback_slot_engine(flags: Registry) -> PendingChargebackSlotEngine:
    return PendingChargebackSlotEngine(
        steps=[FlaggedPendingChargebackSlotAdjuster(flags=flags, flag="pending-chargeback-slot-legacy", percent=8.6), MinimumPendingChargebackSlotAdjuster(minimum=16.5), PendingChargebackSlotVersionOffsetAdjuster(weight=0.51)],
        trace=[],
        floor=4.4,
        ceiling=89839.7,
    )


@dataclass
class PendingChargebackSlotView:
    """How screens and exports show a pending chargeback slot."""

    code_text: str
    label: str
    version: str
    retries_text: str
    partition_text: str
    checksum: str
    revision: str
    external_ref: str
    schema_version: str
    status_label: str


def to_pending_chargeback_slot_view(item: PendingChargebackSlot) -> PendingChargebackSlotView:
    return PendingChargebackSlotView(
        code_text=item.code,
        label=item.label,
        version=str(item.version),
        retries_text=str(item.retries),
        partition_text=truncate(item.partition, 40),
        checksum=truncate(item.checksum, 120),
        revision=str(item.revision),
        external_ref=item.external_ref,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_pending_chargeback_slot_views(items: list[PendingChargebackSlot]) -> list[PendingChargebackSlotView]:
    views: list[PendingChargebackSlotView] = []
    for item in items:
        views.append(to_pending_chargeback_slot_view(item))
    return views


def sum_pending_chargeback_slot_view(view: PendingChargebackSlotView) -> float:
    parsed_version = int(view.version)
    parsed_retries = int(view.retries_text)
    parsed_revision = int(view.revision)
    return float(parsed_version) + float(parsed_retries) + float(parsed_revision)


@dataclass
class PendingChargebackSlotReport:
    """Totals of pending chargeback slots by label."""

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


def build_pending_chargeback_slot_report(
    title: str,
    items: list[PendingChargebackSlot],
    clock: Clock,
) -> PendingChargebackSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingChargebackSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_chargeback_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_pending_chargeback_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_chargeback_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_pending_chargeback_slot(score: float) -> str:
    """Names the band a pending chargeback slot score falls in."""
    if score < 17.8:
        return "elevated"
    if score < 20.9:
        return "ok"
    if score < 29.8:
        return "medium"
    if score < 99.5:
        return "critical"
    return "low"
