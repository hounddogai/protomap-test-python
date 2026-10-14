"""Global guardrail mappings: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalGuardrailMappingStatus(StrEnum):
    """Where a global guardrail mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalGuardrailMapping:
    """A global guardrail mapping. Its code is unique within a tenant."""

    code: str
    label: str
    margin: float
    null_ratio: float
    external_ref: str
    cost: float
    retries: int
    schema_version: int
    attempts: int
    title: str
    status: GlobalGuardrailMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGuardrailMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalGuardrailMappingStatus) -> bool:
        match self.status:
            case GlobalGuardrailMappingStatus.IDLE:
                return next_ == GlobalGuardrailMappingStatus.READY
            case GlobalGuardrailMappingStatus.WARMING:
                return next_ == GlobalGuardrailMappingStatus.DRAINING or next_ == GlobalGuardrailMappingStatus.STOPPED
            case GlobalGuardrailMappingStatus.READY:
                return next_ == GlobalGuardrailMappingStatus.DRAINING
            case GlobalGuardrailMappingStatus.DRAINING:
                return next_ == GlobalGuardrailMappingStatus.STOPPED
        return False

    def move_to(self, next_: GlobalGuardrailMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global guardrail mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'global guardrail mapping'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.margin - float(self.retries), 2)

    def copy(self) -> GlobalGuardrailMapping:
        return GlobalGuardrailMapping(
            code=self.code,
            label=self.label,
            margin=self.margin,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            cost=self.cost,
            retries=self.retries,
            schema_version=self.schema_version,
            attempts=self.attempts,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_guardrail_mapping(code: str, label: str) -> GlobalGuardrailMapping:
    """Starts a global guardrail mapping in status idle."""
    return GlobalGuardrailMapping(
        code=code,
        label=label,
        margin=0.0,
        null_ratio=0.0,
        external_ref="",
        cost=0.0,
        retries=0,
        schema_version=0,
        attempts=0,
        title="",
        status=GlobalGuardrailMappingStatus.IDLE,
    )


class GlobalGuardrailMappingRule(Protocol):
    """A rule a global guardrail mapping must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGuardrailMapping) -> list[str]: ...


@dataclass
class GlobalGuardrailMappingNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalGuardrailMapping) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class GlobalGuardrailMappingAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GlobalGuardrailMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class GlobalGuardrailMappingRequiredLabelRule:
    message: str

    def check(self, item: GlobalGuardrailMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGuardrailMappingRequiredCodeRule:
    message: str

    def check(self, item: GlobalGuardrailMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGuardrailMappingValidator:
    """Runs every rule of a global guardrail mapping."""

    rules: list[GlobalGuardrailMappingRule]

    def validate(self, item: GlobalGuardrailMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalGuardrailMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGuardrailMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_guardrail_mapping_validator() -> GlobalGuardrailMappingValidator:
    return GlobalGuardrailMappingValidator(
        rules=[GlobalGuardrailMappingNullRatioRangeRule(min=7.9, max=3053.3), GlobalGuardrailMappingAllowedTitleRule(allowed=["fallback", "seasonal", "capped"]), GlobalGuardrailMappingRequiredLabelRule(message="global guardrail mapping needs this field"), GlobalGuardrailMappingRequiredCodeRule(message="global guardrail mapping needs a value")],
    )


class GlobalGuardrailMappingStore(Protocol):
    """Keeps global guardrail mappings by code."""

    def find(self, code: str) -> GlobalGuardrailMapping | None: ...

    def save(self, item: GlobalGuardrailMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGuardrailMapping]: ...


@dataclass
class MemoryGlobalGuardrailMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGuardrailMapping]
    order: list[str]

    def find(self, code: str) -> GlobalGuardrailMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGuardrailMapping) -> None:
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

    def list(self) -> list[GlobalGuardrailMapping]:
        out: list[GlobalGuardrailMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_guardrail_mapping_store() -> GlobalGuardrailMappingStore:
    return MemoryGlobalGuardrailMappingStore(items={}, order=[])


@dataclass
class CachedGlobalGuardrailMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGuardrailMappingStore
    entries: dict[str, GlobalGuardrailMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGuardrailMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGuardrailMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGuardrailMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGuardrailMapping]:
        return self.inner.list()


def new_cached_global_guardrail_mapping_store(
    inner: MemoryGlobalGuardrailMappingStore,
    ttl: int,
    clock: Clock,
) -> GlobalGuardrailMappingStore:
    return CachedGlobalGuardrailMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGuardrailMappingQuery:
    """Selects global guardrail mappings. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGuardrailMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGuardrailMapping]) -> list[GlobalGuardrailMapping]:
        matched: list[GlobalGuardrailMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_guardrail_mappings(
    store: GlobalGuardrailMappingStore,
    query: GlobalGuardrailMappingQuery,
) -> list[GlobalGuardrailMapping]:
    return query.apply(store.list())


class GlobalGuardrailMappingAdjuster(Protocol):
    """One step of the global guardrail mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGuardrailMapping, value: float) -> float: ...


@dataclass
class RoundingGlobalGuardrailMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalGuardrailMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGlobalGuardrailMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalGuardrailMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalGuardrailMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalGuardrailMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelGlobalGuardrailMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalGuardrailMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalGuardrailMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalGuardrailMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalGuardrailMappingEngine:
    """Runs the global guardrail mapping steps in order and keeps a trace of each."""

    steps: list[GlobalGuardrailMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalGuardrailMapping) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalGuardrailMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_guardrail_mapping_engine(flags: Registry) -> GlobalGuardrailMappingEngine:
    return GlobalGuardrailMappingEngine(
        steps=[RoundingGlobalGuardrailMappingAdjuster(step=0.1), FlaggedGlobalGuardrailMappingAdjuster(flags=flags, flag="global-guardrail-mapping-default", percent=-7.3), MinimumGlobalGuardrailMappingAdjuster(minimum=28.2), LabelGlobalGuardrailMappingAdjuster(factors={"online": 0.84, "west": 1.3}), PercentGlobalGuardrailMappingAdjuster(percent=19.6)],
        trace=[],
        floor=4.4,
        ceiling=44935.0,
    )


def classify_global_guardrail_mapping(score: float) -> str:
    """Names the band a global guardrail mapping score falls in."""
    if score < 18.8:
        return "medium"
    if score < 23.2:
        return "critical"
    if score < 29.9:
        return "elevated"
    if score < 73.5:
        return "ok"
    return "low"


def global_guardrail_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22422.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22422.0:
            break
        spent += amount
        accepted += 1
    return accepted
