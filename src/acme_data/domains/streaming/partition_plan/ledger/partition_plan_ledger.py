"""Partition plan ledgers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PartitionPlanLedgerStatus(StrEnum):
    """Where a partition plan ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanLedger:
    """A partition plan ledger as the partition plan team keeps it."""

    code: str
    title: str
    drift: float
    approved: bool
    null_ratio: float
    sequence: int
    status: PartitionPlanLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanLedgerStatus) -> bool:
        match self.status:
            case PartitionPlanLedgerStatus.PROPOSED:
                match next_:
                    case PartitionPlanLedgerStatus.REJECTED:
                        return True
                return False
            case PartitionPlanLedgerStatus.APPROVED:
                return next_ == PartitionPlanLedgerStatus.REJECTED
            case PartitionPlanLedgerStatus.REJECTED:
                return next_ == PartitionPlanLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: PartitionPlanLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.sequence) + self.drift, 2)

    def copy(self) -> PartitionPlanLedger:
        return PartitionPlanLedger(
            code=self.code,
            title=self.title,
            drift=self.drift,
            approved=self.approved,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_ledger(code: str, title: str) -> PartitionPlanLedger:
    """Starts a partition plan ledger in status proposed."""
    return PartitionPlanLedger(
        code=code,
        title=title,
        drift=0.0,
        approved=False,
        null_ratio=0.0,
        sequence=0,
        status=PartitionPlanLedgerStatus.PROPOSED,
    )


class PartitionPlanLedgerRule(Protocol):
    """A rule a partition plan ledger must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanLedger) -> list[str]: ...


@dataclass
class PartitionPlanLedgerCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanLedgerDriftRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanLedger) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanLedgerCodeLengthRule:
    max_length: int

    def check(self, item: PartitionPlanLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanLedgerApprovedGuardRule:
    limit: float

    def check(self, item: PartitionPlanLedger) -> list[str]:
        if item.approved and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while approved"]
        return []


@dataclass
class PartitionPlanLedgerSequenceRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanLedger) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanLedgerValidator:
    """Runs every rule of a partition plan ledger."""

    rules: list[PartitionPlanLedgerRule]

    def validate(self, item: PartitionPlanLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_ledger_validator() -> PartitionPlanLedgerValidator:
    return PartitionPlanLedgerValidator(
        rules=[PartitionPlanLedgerCodePrefixRule(prefix="OPS"), PartitionPlanLedgerDriftRangeRule(min=7.4, max=1941.9), PartitionPlanLedgerCodeLengthRule(max_length=64), PartitionPlanLedgerApprovedGuardRule(limit=7.9), PartitionPlanLedgerSequenceRangeRule(min=86400, max=86400)],
    )


class PartitionPlanLedgerStore(Protocol):
    """Keeps partition plan ledgers by code."""

    def find(self, code: str) -> PartitionPlanLedger | None: ...

    def save(self, item: PartitionPlanLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanLedger]: ...


@dataclass
class MemoryPartitionPlanLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanLedger]
    order: list[str]

    def find(self, code: str) -> PartitionPlanLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanLedger) -> None:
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

    def list(self) -> list[PartitionPlanLedger]:
        out: list[PartitionPlanLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_ledger_store() -> PartitionPlanLedgerStore:
    return MemoryPartitionPlanLedgerStore(items={}, order=[])


@dataclass
class CachedPartitionPlanLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanLedgerStore
    entries: dict[str, PartitionPlanLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanLedger]:
        return self.inner.list()


def new_cached_partition_plan_ledger_store(
    inner: MemoryPartitionPlanLedgerStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanLedgerStore:
    return CachedPartitionPlanLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanLedgerQuery:
    """Selects partition plan ledgers. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanLedger]) -> list[PartitionPlanLedger]:
        matched: list[PartitionPlanLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_ledgers(
    store: PartitionPlanLedgerStore,
    query: PartitionPlanLedgerQuery,
) -> list[PartitionPlanLedger]:
    return query.apply(store.list())


class PartitionPlanLedgerStep(Protocol):
    """One step of the partition plan ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanLedger, value: float) -> float: ...


@dataclass
class TitlePartitionPlanLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PartitionPlanLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPartitionPlanLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPartitionPlanLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPartitionPlanLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPartitionPlanLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanLedgerEngine:
    """Runs the partition plan ledger steps in order and keeps a trace of each."""

    steps: list[PartitionPlanLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PartitionPlanLedger) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_partition_plan_ledger_engine(flags: Registry) -> PartitionPlanLedgerEngine:
    return PartitionPlanLedgerEngine(
        steps=[TitlePartitionPlanLedgerAdjuster(factors={"west": 1.03, "central": 0.97, "north": 1.02}), PercentPartitionPlanLedgerAdjuster(percent=1.9), CapPartitionPlanLedgerAdjuster(cap=43232.0), TieredPartitionPlanLedgerAdjuster(bounds=[605.0, 3997.0, 8379.0], rates=[0.94, 1.09, 0.82]), FlaggedPartitionPlanLedgerAdjuster(flags=flags, flag="partition-plan-ledger-manual", percent=5.4)],
        trace=[],
        floor=2.2,
        ceiling=65877.2,
    )


@dataclass
class PartitionPlanLedgerService:
    """Moves partition plan ledgers through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanLedgerStore
    validator: PartitionPlanLedgerValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanLedgerStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanLedgerStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_partition_plan_ledger_service(
    store: PartitionPlanLedgerStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanLedgerService:
    return PartitionPlanLedgerService(
        store=store,
        validator=default_partition_plan_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_ledger_engine(flags),
    )


def merge_partition_plan_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_partition_plan_ledger_code(code: str) -> str:
    """Puts a partition plan ledger code in its canonical PPL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPL-"):
        return clean
    return f"PPL-{clean.replace(' ', '-')}"


def partition_plan_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def partition_plan_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
