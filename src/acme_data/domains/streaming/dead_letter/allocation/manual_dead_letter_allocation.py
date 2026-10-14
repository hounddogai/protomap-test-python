"""Manual dead letter allocations: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.draft.replay_schedule import normalize_replay_schedule_code
from acme_data.domains.streaming.replay.draft.seasonal_replay_bundle import SeasonalReplayBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualDeadLetterAllocationStatus(StrEnum):
    """Where a manual dead letter allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualDeadLetterAllocation:
    """A manual dead letter allocation. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    dataset_id: str
    discount: float
    margin: float
    grace_days: int
    status: ManualDeadLetterAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeadLetterAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualDeadLetterAllocationStatus) -> bool:
        match self.status:
            case ManualDeadLetterAllocationStatus.DRAFT:
                return next_ == ManualDeadLetterAllocationStatus.PENDING
            case ManualDeadLetterAllocationStatus.PENDING:
                match next_:
                    case ManualDeadLetterAllocationStatus.ACTIVE | ManualDeadLetterAllocationStatus.SUSPENDED:
                        return True
                return False
            case ManualDeadLetterAllocationStatus.ACTIVE:
                return next_ == ManualDeadLetterAllocationStatus.SUSPENDED
            case ManualDeadLetterAllocationStatus.SUSPENDED:
                return next_ == ManualDeadLetterAllocationStatus.CLOSED
        return False

    def move_to(self, next_: ManualDeadLetterAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dead letter allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) - self.margin, 2)

    def copy(self) -> ManualDeadLetterAllocation:
        return ManualDeadLetterAllocation(
            code=self.code,
            label=self.label,
            column=self.column,
            dataset_id=self.dataset_id,
            discount=self.discount,
            margin=self.margin,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_dead_letter_allocation(code: str, label: str) -> ManualDeadLetterAllocation:
    """Starts a manual dead letter allocation in status draft."""
    return ManualDeadLetterAllocation(
        code=code,
        label=label,
        column="",
        dataset_id="",
        discount=0.0,
        margin=0.0,
        grace_days=0,
        status=ManualDeadLetterAllocationStatus.DRAFT,
    )


class ManualDeadLetterAllocationRule(Protocol):
    """A rule a manual dead letter allocation must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeadLetterAllocation) -> list[str]: ...


@dataclass
class ManualDeadLetterAllocationCodePrefixRule:
    prefix: str

    def check(self, item: ManualDeadLetterAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualDeadLetterAllocationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualDeadLetterAllocation) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ManualDeadLetterAllocationRequiredLabelRule:
    message: str

    def check(self, item: ManualDeadLetterAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDeadLetterAllocationDatasetIdLengthRule:
    max_length: int

    def check(self, item: ManualDeadLetterAllocation) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeadLetterAllocationValidator:
    """Runs every rule of a manual dead letter allocation."""

    rules: list[ManualDeadLetterAllocationRule]

    def validate(self, item: ManualDeadLetterAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDeadLetterAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeadLetterAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dead_letter_allocation_validator() -> ManualDeadLetterAllocationValidator:
    return ManualDeadLetterAllocationValidator(
        rules=[ManualDeadLetterAllocationCodePrefixRule(prefix="REF"), ManualDeadLetterAllocationGraceDaysRangeRule(min=64, max=3600), ManualDeadLetterAllocationRequiredLabelRule(message="manual dead letter allocation needs this field"), ManualDeadLetterAllocationDatasetIdLengthRule(max_length=64)],
    )


class ManualDeadLetterAllocationStore(Protocol):
    """Keeps manual dead letter allocations by code."""

    def find(self, code: str) -> ManualDeadLetterAllocation | None: ...

    def save(self, item: ManualDeadLetterAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeadLetterAllocation]: ...


@dataclass
class MemoryManualDeadLetterAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeadLetterAllocation]
    order: list[str]

    def find(self, code: str) -> ManualDeadLetterAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeadLetterAllocation) -> None:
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

    def list(self) -> list[ManualDeadLetterAllocation]:
        out: list[ManualDeadLetterAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_dead_letter_allocation_store() -> ManualDeadLetterAllocationStore:
    return MemoryManualDeadLetterAllocationStore(items={}, order=[])


@dataclass
class CachedManualDeadLetterAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeadLetterAllocationStore
    entries: dict[str, ManualDeadLetterAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeadLetterAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeadLetterAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeadLetterAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeadLetterAllocation]:
        return self.inner.list()


def new_cached_manual_dead_letter_allocation_store(
    inner: MemoryManualDeadLetterAllocationStore,
    ttl: int,
    clock: Clock,
) -> ManualDeadLetterAllocationStore:
    return CachedManualDeadLetterAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeadLetterAllocationQuery:
    """Selects manual dead letter allocations. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeadLetterAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeadLetterAllocation]) -> list[ManualDeadLetterAllocation]:
        matched: list[ManualDeadLetterAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_dead_letter_allocations(
    store: ManualDeadLetterAllocationStore,
    query: ManualDeadLetterAllocationQuery,
) -> list[ManualDeadLetterAllocation]:
    return query.apply(store.list())


class ManualDeadLetterAllocationAdjuster(Protocol):
    """One step of the manual dead letter allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeadLetterAllocation, value: float) -> float: ...


@dataclass
class FlaggedManualDeadLetterAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualDeadLetterAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualDeadLetterAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDeadLetterAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredManualDeadLetterAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualDeadLetterAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualDeadLetterAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDeadLetterAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelManualDeadLetterAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualDeadLetterAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualDeadLetterAllocationEngine:
    """Runs the manual dead letter allocation steps in order and keeps a trace of each."""

    steps: list[ManualDeadLetterAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualDeadLetterAllocation) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDeadLetterAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_dead_letter_allocation_engine(flags: Registry) -> ManualDeadLetterAllocationEngine:
    return ManualDeadLetterAllocationEngine(
        steps=[FlaggedManualDeadLetterAllocationAdjuster(flags=flags, flag="manual-dead-letter-allocation-rolling", percent=-7.0), CapManualDeadLetterAllocationAdjuster(cap=33705.0), TieredManualDeadLetterAllocationAdjuster(bounds=[1780.0, 7751.0, 8522.0], rates=[0.85, 0.97, 1.17]), RoundingManualDeadLetterAllocationAdjuster(step=0.25), LabelManualDeadLetterAllocationAdjuster(factors={"retail": 1.19})],
        trace=[],
        floor=4.1,
        ceiling=79182.3,
    )


@dataclass
class ManualDeadLetterAllocationReport:
    """Totals of manual dead letter allocations by label."""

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


def build_manual_dead_letter_allocation_report(
    title: str,
    items: list[ManualDeadLetterAllocation],
    clock: Clock,
) -> ManualDeadLetterAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualDeadLetterAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualDeadLetterAllocationDesk:
    """Moves manual dead letter allocations through their life cycle and keeps a journal of what it did."""

    store: ManualDeadLetterAllocationStore
    validator: ManualDeadLetterAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ManualDeadLetterAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDeadLetterAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDeadLetterAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dead letter allocation {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_manual_dead_letter_allocation_desk(
    store: ManualDeadLetterAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ManualDeadLetterAllocationDesk:
    return ManualDeadLetterAllocationDesk(
        store=store,
        validator=default_manual_dead_letter_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_dead_letter_allocation_engine(flags),
    )


def manual_dead_letter_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35345.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35345.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_dead_letter_allocation_code(code: str) -> str:
    """Puts a manual dead letter allocation code in its canonical MDLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MDLA-"):
        return clean
    return f"MDLA-{clean.replace(' ', '-')}"


def manual_dead_letter_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_manual_dead_letter_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-dead-letter-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_seasonal_replay_bundles_for_allocation(items: list[SeasonalReplayBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_dead_letter_allocations_from_bundle(
    items: list[SeasonalReplayBundle],
) -> list[ManualDeadLetterAllocation]:
    out: list[ManualDeadLetterAllocation] = []
    for item in items:
        derived = new_manual_dead_letter_allocation(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_manual_dead_letter_allocation(item: ManualDeadLetterAllocation) -> str:
    return normalize_replay_schedule_code(item.code)
