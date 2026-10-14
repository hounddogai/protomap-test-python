"""Legacy dimension ledgers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyDimensionLedgerStatus(StrEnum):
    """Where a legacy dimension ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyDimensionLedger:
    """One legacy dimension ledger, with what the planners need to act on it."""

    code: str
    title: str
    external_ref: str
    row_count: int
    version: int
    status: LegacyDimensionLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDimensionLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyDimensionLedgerStatus) -> bool:
        match self.status:
            case LegacyDimensionLedgerStatus.PLANNED:
                match next_:
                    case LegacyDimensionLedgerStatus.SCHEDULED | LegacyDimensionLedgerStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyDimensionLedgerStatus.SCHEDULED:
                return next_ == LegacyDimensionLedgerStatus.IN_PROGRESS
            case LegacyDimensionLedgerStatus.IN_PROGRESS:
                return next_ == LegacyDimensionLedgerStatus.COMPLETED or next_ == LegacyDimensionLedgerStatus.CANCELLED
            case LegacyDimensionLedgerStatus.COMPLETED:
                return next_ == LegacyDimensionLedgerStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyDimensionLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dimension ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(float(self.row_count) - float(self.version), 2)

    def copy(self) -> LegacyDimensionLedger:
        return LegacyDimensionLedger(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            row_count=self.row_count,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_dimension_ledger(code: str, title: str) -> LegacyDimensionLedger:
    """Starts a legacy dimension ledger in status planned."""
    return LegacyDimensionLedger(
        code=code,
        title=title,
        external_ref="",
        row_count=0,
        version=0,
        status=LegacyDimensionLedgerStatus.PLANNED,
    )


class LegacyDimensionLedgerRule(Protocol):
    """A rule a legacy dimension ledger must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDimensionLedger) -> list[str]: ...


@dataclass
class LegacyDimensionLedgerAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyDimensionLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class LegacyDimensionLedgerRequiredExternalRefRule:
    message: str

    def check(self, item: LegacyDimensionLedger) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDimensionLedgerTitleLengthRule:
    max_length: int

    def check(self, item: LegacyDimensionLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDimensionLedgerCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDimensionLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDimensionLedgerCodeLengthRule:
    max_length: int

    def check(self, item: LegacyDimensionLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDimensionLedgerValidator:
    """Runs every rule of a legacy dimension ledger."""

    rules: list[LegacyDimensionLedgerRule]

    def validate(self, item: LegacyDimensionLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyDimensionLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDimensionLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dimension_ledger_validator() -> LegacyDimensionLedgerValidator:
    return LegacyDimensionLedgerValidator(
        rules=[LegacyDimensionLedgerAllowedTitleRule(allowed=["legacy"]), LegacyDimensionLedgerRequiredExternalRefRule(message="legacy dimension ledger needs a value"), LegacyDimensionLedgerTitleLengthRule(max_length=16), LegacyDimensionLedgerCodePrefixRule(prefix="REF"), LegacyDimensionLedgerCodeLengthRule(max_length=64)],
    )


class LegacyDimensionLedgerStore(Protocol):
    """Keeps legacy dimension ledgers by code."""

    def find(self, code: str) -> LegacyDimensionLedger | None: ...

    def save(self, item: LegacyDimensionLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDimensionLedger]: ...


@dataclass
class MemoryLegacyDimensionLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDimensionLedger]
    order: list[str]

    def find(self, code: str) -> LegacyDimensionLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDimensionLedger) -> None:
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

    def list(self) -> list[LegacyDimensionLedger]:
        out: list[LegacyDimensionLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dimension_ledger_store() -> LegacyDimensionLedgerStore:
    return MemoryLegacyDimensionLedgerStore(items={}, order=[])


@dataclass
class CachedLegacyDimensionLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDimensionLedgerStore
    entries: dict[str, LegacyDimensionLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDimensionLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDimensionLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDimensionLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDimensionLedger]:
        return self.inner.list()


def new_cached_legacy_dimension_ledger_store(
    inner: MemoryLegacyDimensionLedgerStore,
    ttl: int,
    clock: Clock,
) -> LegacyDimensionLedgerStore:
    return CachedLegacyDimensionLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDimensionLedgerQuery:
    """Selects legacy dimension ledgers. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDimensionLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDimensionLedger]) -> list[LegacyDimensionLedger]:
        matched: list[LegacyDimensionLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dimension_ledgers(
    store: LegacyDimensionLedgerStore,
    query: LegacyDimensionLedgerQuery,
) -> list[LegacyDimensionLedger]:
    return query.apply(store.list())


class LegacyDimensionLedgerStep(Protocol):
    """One step of the legacy dimension ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDimensionLedger, value: float) -> float: ...


@dataclass
class TitleLegacyDimensionLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyDimensionLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLegacyDimensionLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyDimensionLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyDimensionLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyDimensionLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyDimensionLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyDimensionLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyDimensionLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDimensionLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyDimensionLedgerEngine:
    """Runs the legacy dimension ledger steps in order and keeps a trace of each."""

    steps: list[LegacyDimensionLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyDimensionLedger) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LegacyDimensionLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_dimension_ledger_engine() -> LegacyDimensionLedgerEngine:
    return LegacyDimensionLedgerEngine(
        steps=[TitleLegacyDimensionLedgerAdjuster(factors={"east": 0.93, "south": 1.04, "online": 1.35}), CapLegacyDimensionLedgerAdjuster(cap=8126.0), PercentLegacyDimensionLedgerAdjuster(percent=23.6), RoundingLegacyDimensionLedgerAdjuster(step=1.0), TieredLegacyDimensionLedgerAdjuster(bounds=[2805.0, 3381.0, 3710.0, 8705.0], rates=[1.08, 1.09, 0.86, 0.9])],
        trace=[],
        floor=3.2,
        ceiling=4563.6,
    )


@dataclass
class LegacyDimensionLedgerCoordinator:
    """Moves legacy dimension ledgers through their life cycle and keeps a journal of what it did."""

    store: LegacyDimensionLedgerStore
    validator: LegacyDimensionLedgerValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDimensionLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDimensionLedgerStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDimensionLedgerStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension ledger {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_legacy_dimension_ledger_coordinator(
    store: LegacyDimensionLedgerStore,
    clock: Clock,
) -> LegacyDimensionLedgerCoordinator:
    return LegacyDimensionLedgerCoordinator(
        store=store,
        validator=default_legacy_dimension_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_dimension_ledger_engine(),
    )


def normalize_legacy_dimension_ledger_code(code: str) -> str:
    """Puts a legacy dimension ledger code in its canonical LDL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDL-"):
        return clean
    return f"LDL-{clean.replace(' ', '-')}"


def probe_legacy_dimension_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-dimension-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
