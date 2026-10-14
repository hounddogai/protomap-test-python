"""Global query plan targets: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_checkpoint.weighted_join_path_score import (
    WeightedJoinPathScore,
    classify_weighted_join_path_score,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class GlobalQueryPlanTargetStatus(StrEnum):
    """Where a global query plan target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalQueryPlanTarget:
    """One global query plan target, with what the planners need to act on it."""

    code: str
    name: str
    minimum: float
    accuracy: float
    category: str
    weight: float
    version: int
    region: str
    source: str
    description: str
    status: GlobalQueryPlanTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryPlanTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryPlanTargetStatus) -> bool:
        match self.status:
            case GlobalQueryPlanTargetStatus.REQUESTED:
                match next_:
                    case GlobalQueryPlanTargetStatus.GRANTED | GlobalQueryPlanTargetStatus.EXPIRED:
                        return True
                return False
            case GlobalQueryPlanTargetStatus.GRANTED:
                match next_:
                    case GlobalQueryPlanTargetStatus.REVOKED:
                        return True
                return False
            case GlobalQueryPlanTargetStatus.REVOKED:
                match next_:
                    case GlobalQueryPlanTargetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalQueryPlanTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query plan target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(self.accuracy + self.minimum, 2)

    def copy(self) -> GlobalQueryPlanTarget:
        return GlobalQueryPlanTarget(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            accuracy=self.accuracy,
            category=self.category,
            weight=self.weight,
            version=self.version,
            region=self.region,
            source=self.source,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_query_plan_target(code: str, name: str) -> GlobalQueryPlanTarget:
    """Starts a global query plan target in status requested."""
    return GlobalQueryPlanTarget(
        code=code,
        name=name,
        minimum=0.0,
        accuracy=0.0,
        category="",
        weight=0.0,
        version=0,
        region="",
        source="",
        description="",
        status=GlobalQueryPlanTargetStatus.REQUESTED,
    )


class GlobalQueryPlanTargetRule(Protocol):
    """A rule a global query plan target must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryPlanTarget) -> list[str]: ...


@dataclass
class GlobalQueryPlanTargetRequiredCodeRule:
    message: str

    def check(self, item: GlobalQueryPlanTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryPlanTargetAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: GlobalQueryPlanTarget) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class GlobalQueryPlanTargetCodeLengthRule:
    max_length: int

    def check(self, item: GlobalQueryPlanTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryPlanTargetCodePrefixRule:
    prefix: str

    def check(self, item: GlobalQueryPlanTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalQueryPlanTargetWeightRangeRule:
    min: float
    max: float

    def check(self, item: GlobalQueryPlanTarget) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalQueryPlanTargetValidator:
    """Runs every rule of a global query plan target."""

    rules: list[GlobalQueryPlanTargetRule]

    def validate(self, item: GlobalQueryPlanTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalQueryPlanTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryPlanTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_plan_target_validator() -> GlobalQueryPlanTargetValidator:
    return GlobalQueryPlanTargetValidator(
        rules=[GlobalQueryPlanTargetRequiredCodeRule(message="global query plan target needs this field"), GlobalQueryPlanTargetAccuracyRangeRule(min=5.6, max=3255.2), GlobalQueryPlanTargetCodeLengthRule(max_length=64), GlobalQueryPlanTargetCodePrefixRule(prefix="Q"), GlobalQueryPlanTargetWeightRangeRule(min=5.1, max=2946.4)],
    )


class GlobalQueryPlanTargetStore(Protocol):
    """Keeps global query plan targets by code."""

    def find(self, code: str) -> GlobalQueryPlanTarget | None: ...

    def save(self, item: GlobalQueryPlanTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryPlanTarget]: ...


@dataclass
class MemoryGlobalQueryPlanTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryPlanTarget]
    order: list[str]

    def find(self, code: str) -> GlobalQueryPlanTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryPlanTarget) -> None:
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

    def list(self) -> list[GlobalQueryPlanTarget]:
        out: list[GlobalQueryPlanTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_plan_target_store() -> GlobalQueryPlanTargetStore:
    return MemoryGlobalQueryPlanTargetStore(items={}, order=[])


@dataclass
class CachedGlobalQueryPlanTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryPlanTargetStore
    entries: dict[str, GlobalQueryPlanTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryPlanTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryPlanTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryPlanTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryPlanTarget]:
        return self.inner.list()


def new_cached_global_query_plan_target_store(
    inner: MemoryGlobalQueryPlanTargetStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryPlanTargetStore:
    return CachedGlobalQueryPlanTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryPlanTargetQuery:
    """Selects global query plan targets. Empty fields match all."""

    category: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryPlanTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryPlanTarget]) -> list[GlobalQueryPlanTarget]:
        matched: list[GlobalQueryPlanTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_plan_targets(
    store: GlobalQueryPlanTargetStore,
    query: GlobalQueryPlanTargetQuery,
) -> list[GlobalQueryPlanTarget]:
    return query.apply(store.list())


class GlobalQueryPlanTargetAdjuster(Protocol):
    """One step of the global query plan target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQueryPlanTarget, value: float) -> float: ...


@dataclass
class RoundingGlobalQueryPlanTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalQueryPlanTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalQueryPlanTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalQueryPlanTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryGlobalQueryPlanTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: GlobalQueryPlanTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalQueryPlanTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalQueryPlanTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalQueryPlanTargetVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: GlobalQueryPlanTarget, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class GlobalQueryPlanTargetEngine:
    """Runs the global query plan target steps in order and keeps a trace of each."""

    steps: list[GlobalQueryPlanTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalQueryPlanTarget) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[GlobalQueryPlanTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_query_plan_target_engine() -> GlobalQueryPlanTargetEngine:
    return GlobalQueryPlanTargetEngine(
        steps=[RoundingGlobalQueryPlanTargetAdjuster(step=0.1), CapGlobalQueryPlanTargetAdjuster(cap=33053.0), CategoryGlobalQueryPlanTargetAdjuster(factors={"north": 1.38, "online": 0.73}), TieredGlobalQueryPlanTargetAdjuster(bounds=[7292.0, 7789.0], rates=[1.15, 1.08]), GlobalQueryPlanTargetVersionOffsetAdjuster(weight=0.61)],
        trace=[],
        floor=1.3,
        ceiling=99837.3,
    )


@dataclass
class GlobalQueryPlanTargetManager:
    """Moves global query plan targets through their life cycle and keeps a journal of what it did."""

    store: GlobalQueryPlanTargetStore
    validator: GlobalQueryPlanTargetValidator
    clock: Clock
    journal: list[str]
    engine: GlobalQueryPlanTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global query plan target {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalQueryPlanTargetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global query plan target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalQueryPlanTargetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global query plan target {code} not found")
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


def new_global_query_plan_target_manager(
    store: GlobalQueryPlanTargetStore,
    clock: Clock,
) -> GlobalQueryPlanTargetManager:
    return GlobalQueryPlanTargetManager(
        store=store,
        validator=default_global_query_plan_target_validator(),
        clock=clock,
        journal=[],
        engine=default_global_query_plan_target_engine(),
    )


def merge_global_query_plan_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_query_plan_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_join_path_scores_for_target(items: list[WeightedJoinPathScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_global_query_plan_targets_from_score(items: list[WeightedJoinPathScore]) -> list[GlobalQueryPlanTarget]:
    out: list[GlobalQueryPlanTarget] = []
    for item in items:
        derived = new_global_query_plan_target(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_global_query_plan_target(item: GlobalQueryPlanTarget) -> str:
    return classify_weighted_join_path_score(item.net_load())
