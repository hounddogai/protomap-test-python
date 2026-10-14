"""Capped experiment slots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedExperimentSlotStatus(StrEnum):
    """Where a capped experiment slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedExperimentSlot:
    """A capped experiment slot. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    summary: str
    approved: bool
    visible: bool
    threshold: float
    status: CappedExperimentSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExperimentSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedExperimentSlotStatus) -> bool:
        match self.status:
            case CappedExperimentSlotStatus.PLANNED:
                return next_ == CappedExperimentSlotStatus.IN_PROGRESS
            case CappedExperimentSlotStatus.SCHEDULED:
                match next_:
                    case CappedExperimentSlotStatus.COMPLETED:
                        return True
                return False
            case CappedExperimentSlotStatus.IN_PROGRESS:
                return next_ == CappedExperimentSlotStatus.COMPLETED
            case CappedExperimentSlotStatus.COMPLETED:
                return next_ == CappedExperimentSlotStatus.CANCELLED
        return False

    def move_to(self, next_: CappedExperimentSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped experiment slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(self.threshold - float(self.schema_version), 2)

    def copy(self) -> CappedExperimentSlot:
        return CappedExperimentSlot(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            summary=self.summary,
            approved=self.approved,
            visible=self.visible,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_experiment_slot(code: str, label: str) -> CappedExperimentSlot:
    """Starts a capped experiment slot in status planned."""
    return CappedExperimentSlot(
        code=code,
        label=label,
        schema_version=0,
        summary="",
        approved=False,
        visible=False,
        threshold=0.0,
        status=CappedExperimentSlotStatus.PLANNED,
    )


class CappedExperimentSlotRule(Protocol):
    """A rule a capped experiment slot must pass. Check returns its problems, or none."""

    def check(self, item: CappedExperimentSlot) -> list[str]: ...


@dataclass
class CappedExperimentSlotCodeLengthRule:
    max_length: int

    def check(self, item: CappedExperimentSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExperimentSlotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CappedExperimentSlot) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class CappedExperimentSlotSummaryLengthRule:
    max_length: int

    def check(self, item: CappedExperimentSlot) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExperimentSlotRequiredLabelRule:
    message: str

    def check(self, item: CappedExperimentSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExperimentSlotRequiredSummaryRule:
    message: str

    def check(self, item: CappedExperimentSlot) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExperimentSlotValidator:
    """Runs every rule of a capped experiment slot."""

    rules: list[CappedExperimentSlotRule]

    def validate(self, item: CappedExperimentSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedExperimentSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExperimentSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_experiment_slot_validator() -> CappedExperimentSlotValidator:
    return CappedExperimentSlotValidator(
        rules=[CappedExperimentSlotCodeLengthRule(max_length=16), CappedExperimentSlotThresholdRangeRule(min=6.7, max=4491.1), CappedExperimentSlotSummaryLengthRule(max_length=32), CappedExperimentSlotRequiredLabelRule(message="capped experiment slot needs an entry"), CappedExperimentSlotRequiredSummaryRule(message="capped experiment slot needs a value")],
    )


class CappedExperimentSlotStore(Protocol):
    """Keeps capped experiment slots by code."""

    def find(self, code: str) -> CappedExperimentSlot | None: ...

    def save(self, item: CappedExperimentSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExperimentSlot]: ...


@dataclass
class MemoryCappedExperimentSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExperimentSlot]
    order: list[str]

    def find(self, code: str) -> CappedExperimentSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExperimentSlot) -> None:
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

    def list(self) -> list[CappedExperimentSlot]:
        out: list[CappedExperimentSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_experiment_slot_store() -> CappedExperimentSlotStore:
    return MemoryCappedExperimentSlotStore(items={}, order=[])


@dataclass
class CachedCappedExperimentSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExperimentSlotStore
    entries: dict[str, CappedExperimentSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExperimentSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExperimentSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExperimentSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExperimentSlot]:
        return self.inner.list()


def new_cached_capped_experiment_slot_store(
    inner: MemoryCappedExperimentSlotStore,
    ttl: int,
    clock: Clock,
) -> CappedExperimentSlotStore:
    return CachedCappedExperimentSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExperimentSlotQuery:
    """Selects capped experiment slots. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExperimentSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExperimentSlot]) -> list[CappedExperimentSlot]:
        matched: list[CappedExperimentSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_experiment_slots(
    store: CappedExperimentSlotStore,
    query: CappedExperimentSlotQuery,
) -> list[CappedExperimentSlot]:
    return query.apply(store.list())


@dataclass
class CappedExperimentSlotReport:
    """Totals of capped experiment slots by label."""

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


def build_capped_experiment_slot_report(
    title: str,
    items: list[CappedExperimentSlot],
    clock: Clock,
) -> CappedExperimentSlotReport:
    groups: dict[str, list[CappedExperimentSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedExperimentSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return CappedExperimentSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedExperimentSlotDesk:
    """Moves capped experiment slots through their life cycle and keeps a journal of what it did."""

    store: CappedExperimentSlotStore
    validator: CappedExperimentSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped experiment slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedExperimentSlotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped experiment slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedExperimentSlotStatus.CANCELLED)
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


def new_capped_experiment_slot_desk(store: CappedExperimentSlotStore, clock: Clock) -> CappedExperimentSlotDesk:
    return CappedExperimentSlotDesk(
        store=store,
        validator=default_capped_experiment_slot_validator(),
        clock=clock,
        journal=[],
    )


def capped_experiment_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_capped_experiment_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-experiment-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_capped_experiment_slot(score: float) -> str:
    """Names the band a capped experiment slot score falls in."""
    if score < 66.2:
        return "ok"
    if score < 71.2:
        return "medium"
    if score < 84.5:
        return "high"
    if score < 99.7:
        return "minimal"
    return "low"


def capped_experiment_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
