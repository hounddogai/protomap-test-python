"""Dimension ledgers: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.agreement.manual_measure_plan import (
    ManualMeasurePlan,
    normalize_manual_measure_plan_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DimensionLedgerStatus(StrEnum):
    """Where a dimension ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionLedger:
    """One dimension ledger, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    category: str
    rate: float
    name: str
    label: str
    retries: int
    model_id: str
    approved: bool
    status: DimensionLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionLedgerStatus) -> bool:
        match self.status:
            case DimensionLedgerStatus.REQUESTED:
                match next_:
                    case DimensionLedgerStatus.REVOKED | DimensionLedgerStatus.EXPIRED:
                        return True
                return False
            case DimensionLedgerStatus.GRANTED:
                match next_:
                    case DimensionLedgerStatus.EXPIRED:
                        return True
                return False
            case DimensionLedgerStatus.REVOKED:
                match next_:
                    case DimensionLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(float(self.schema_version) + self.rate, 2)

    def copy(self) -> DimensionLedger:
        return DimensionLedger(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            category=self.category,
            rate=self.rate,
            name=self.name,
            label=self.label,
            retries=self.retries,
            model_id=self.model_id,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_dimension_ledger(code: str, title: str) -> DimensionLedger:
    """Starts a dimension ledger in status requested."""
    return DimensionLedger(
        code=code,
        title=title,
        schema_version=0,
        category="",
        rate=0.0,
        name="",
        label="",
        retries=0,
        model_id="",
        approved=False,
        status=DimensionLedgerStatus.REQUESTED,
    )


class DimensionLedgerRule(Protocol):
    """A rule a dimension ledger must pass. Check returns its problems, or none."""

    def check(self, item: DimensionLedger) -> list[str]: ...


@dataclass
class DimensionLedgerRequiredCategoryRule:
    message: str

    def check(self, item: DimensionLedger) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionLedgerApprovedGuardRule:
    limit: int

    def check(self, item: DimensionLedger) -> list[str]:
        if item.approved and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while approved"]
        return []


@dataclass
class DimensionLedgerNameLengthRule:
    max_length: int

    def check(self, item: DimensionLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionLedgerAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DimensionLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class DimensionLedgerCodePrefixRule:
    prefix: str

    def check(self, item: DimensionLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionLedgerValidator:
    """Runs every rule of a dimension ledger."""

    rules: list[DimensionLedgerRule]

    def validate(self, item: DimensionLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_ledger_validator() -> DimensionLedgerValidator:
    return DimensionLedgerValidator(
        rules=[DimensionLedgerRequiredCategoryRule(message="dimension ledger needs this field"), DimensionLedgerApprovedGuardRule(limit=64), DimensionLedgerNameLengthRule(max_length=86400), DimensionLedgerAllowedLabelRule(allowed=["pending", "adaptive", "legacy"]), DimensionLedgerCodePrefixRule(prefix="X")],
    )


class DimensionLedgerStore(Protocol):
    """Keeps dimension ledgers by code."""

    def find(self, code: str) -> DimensionLedger | None: ...

    def save(self, item: DimensionLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionLedger]: ...


@dataclass
class MemoryDimensionLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionLedger]
    order: list[str]

    def find(self, code: str) -> DimensionLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionLedger) -> None:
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

    def list(self) -> list[DimensionLedger]:
        out: list[DimensionLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_ledger_store() -> DimensionLedgerStore:
    return MemoryDimensionLedgerStore(items={}, order=[])


@dataclass
class CachedDimensionLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionLedgerStore
    entries: dict[str, DimensionLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionLedger]:
        return self.inner.list()


def new_cached_dimension_ledger_store(
    inner: MemoryDimensionLedgerStore,
    ttl: int,
    clock: Clock,
) -> DimensionLedgerStore:
    return CachedDimensionLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionLedgerQuery:
    """Selects dimension ledgers. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionLedger]) -> list[DimensionLedger]:
        matched: list[DimensionLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_ledgers(store: DimensionLedgerStore, query: DimensionLedgerQuery) -> list[DimensionLedger]:
    return query.apply(store.list())


class DimensionLedgerAdjuster(Protocol):
    """One step of the dimension ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionLedger, value: float) -> float: ...


@dataclass
class RoundingDimensionLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDimensionLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDimensionLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDimensionLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DimensionLedgerRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: DimensionLedger, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentDimensionLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DimensionLedgerEngine:
    """Runs the dimension ledger steps in order and keeps a trace of each."""

    steps: list[DimensionLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionLedger) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[DimensionLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_ledger_engine(flags: Registry) -> DimensionLedgerEngine:
    return DimensionLedgerEngine(
        steps=[RoundingDimensionLedgerAdjuster(step=0.5), MinimumDimensionLedgerAdjuster(minimum=46.4), FlaggedDimensionLedgerAdjuster(flags=flags, flag="dimension-ledger-tiered", percent=4.9), CapDimensionLedgerAdjuster(cap=37651.0), DimensionLedgerRetriesOffsetAdjuster(weight=0.38), PercentDimensionLedgerAdjuster(percent=12.9)],
        trace=[],
        floor=2.5,
        ceiling=81640.7,
    )


@dataclass
class DimensionLedgerView:
    """How screens and exports show a dimension ledger."""

    code: str
    title_text: str
    schema_version_text: str
    category_text: str
    rate: str
    name: str
    label: str
    retries: str
    model_id: str
    approved: str
    status_label: str


def to_dimension_ledger_view(item: DimensionLedger) -> DimensionLedgerView:
    return DimensionLedgerView(
        code=item.code,
        title_text=item.title,
        schema_version_text=str(item.schema_version),
        category_text=item.category,
        rate=format(item.rate, ".2f"),
        name=truncate(item.name, 64),
        label=truncate(item.label, 64),
        retries=str(item.retries),
        model_id=item.model_id,
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_dimension_ledger_views(items: list[DimensionLedger]) -> list[DimensionLedgerView]:
    views: list[DimensionLedgerView] = []
    for item in items:
        views.append(to_dimension_ledger_view(item))
    return views


def sum_dimension_ledger_view(view: DimensionLedgerView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_rate = float(view.rate)
    parsed_retries = int(view.retries)
    return float(parsed_schema_version) + parsed_rate + float(parsed_retries)


def dimension_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37604.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37604.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_dimension_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_measure_plans_for_ledger(items: list[ManualMeasurePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_dimension_ledgers_from_plan(items: list[ManualMeasurePlan]) -> list[DimensionLedger]:
    out: list[DimensionLedger] = []
    for item in items:
        derived = new_dimension_ledger(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_dimension_ledger(item: DimensionLedger) -> str:
    return normalize_manual_measure_plan_code(item.code)
