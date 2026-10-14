"""Warehouse credit policies: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class WarehouseCreditPolicyStatus(StrEnum):
    """Where a warehouse credit policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WarehouseCreditPolicy:
    """A warehouse credit policy. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    owner_id: str
    floor_value: float
    sample_rate: float
    checksum: str
    threshold: float
    null_ratio: float
    timezone: str
    status: WarehouseCreditPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditPolicyStatus) -> bool:
        match self.status:
            case WarehouseCreditPolicyStatus.OPEN:
                match next_:
                    case WarehouseCreditPolicyStatus.ARCHIVED:
                        return True
                return False
            case WarehouseCreditPolicyStatus.IN_REVIEW:
                return next_ == WarehouseCreditPolicyStatus.ARCHIVED
            case WarehouseCreditPolicyStatus.RESOLVED:
                return next_ == WarehouseCreditPolicyStatus.REOPENED or next_ == WarehouseCreditPolicyStatus.ARCHIVED
            case WarehouseCreditPolicyStatus.REOPENED:
                return next_ == WarehouseCreditPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: WarehouseCreditPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(self.sample_rate - self.null_ratio, 2)

    def copy(self) -> WarehouseCreditPolicy:
        return WarehouseCreditPolicy(
            code=self.code,
            label=self.label,
            segment=self.segment,
            owner_id=self.owner_id,
            floor_value=self.floor_value,
            sample_rate=self.sample_rate,
            checksum=self.checksum,
            threshold=self.threshold,
            null_ratio=self.null_ratio,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_warehouse_credit_policy(code: str, label: str) -> WarehouseCreditPolicy:
    """Starts a warehouse credit policy in status open."""
    return WarehouseCreditPolicy(
        code=code,
        label=label,
        segment="",
        owner_id="",
        floor_value=0.0,
        sample_rate=0.0,
        checksum="",
        threshold=0.0,
        null_ratio=0.0,
        timezone="",
        status=WarehouseCreditPolicyStatus.OPEN,
    )


class WarehouseCreditPolicyRule(Protocol):
    """A rule a warehouse credit policy must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditPolicy) -> list[str]: ...


@dataclass
class WarehouseCreditPolicyRequiredSegmentRule:
    message: str

    def check(self, item: WarehouseCreditPolicy) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditPolicyFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditPolicy) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditPolicyThresholdRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditPolicy) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditPolicyRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditPolicyLabelLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditPolicyValidator:
    """Runs every rule of a warehouse credit policy."""

    rules: list[WarehouseCreditPolicyRule]

    def validate(self, item: WarehouseCreditPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_policy_validator() -> WarehouseCreditPolicyValidator:
    return WarehouseCreditPolicyValidator(
        rules=[WarehouseCreditPolicyRequiredSegmentRule(message="warehouse credit policy needs this field"), WarehouseCreditPolicyFloorValueRangeRule(min=3.8, max=4361.6), WarehouseCreditPolicyThresholdRangeRule(min=7.7, max=3907.6), WarehouseCreditPolicyRequiredCodeRule(message="warehouse credit policy needs a value"), WarehouseCreditPolicyLabelLengthRule(max_length=120)],
    )


class WarehouseCreditPolicyStore(Protocol):
    """Keeps warehouse credit policies by code."""

    def find(self, code: str) -> WarehouseCreditPolicy | None: ...

    def save(self, item: WarehouseCreditPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditPolicy]: ...


@dataclass
class MemoryWarehouseCreditPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditPolicy]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditPolicy) -> None:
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

    def list(self) -> list[WarehouseCreditPolicy]:
        out: list[WarehouseCreditPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_policy_store() -> WarehouseCreditPolicyStore:
    return MemoryWarehouseCreditPolicyStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditPolicyStore
    entries: dict[str, WarehouseCreditPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditPolicy]:
        return self.inner.list()


def new_cached_warehouse_credit_policy_store(
    inner: MemoryWarehouseCreditPolicyStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditPolicyStore:
    return CachedWarehouseCreditPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditPolicyQuery:
    """Selects warehouse credit policies. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditPolicy) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditPolicy]) -> list[WarehouseCreditPolicy]:
        matched: list[WarehouseCreditPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_policies(
    store: WarehouseCreditPolicyStore,
    query: WarehouseCreditPolicyQuery,
) -> list[WarehouseCreditPolicy]:
    return query.apply(store.list())


class WarehouseCreditPolicyStep(Protocol):
    """One step of the warehouse credit policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditPolicy, value: float) -> float: ...


@dataclass
class MinimumWarehouseCreditPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WarehouseCreditPolicyFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: WarehouseCreditPolicy, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentWarehouseCreditPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWarehouseCreditPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WarehouseCreditPolicyEngine:
    """Runs the warehouse credit policy steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WarehouseCreditPolicy) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[WarehouseCreditPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_warehouse_credit_policy_engine() -> WarehouseCreditPolicyEngine:
    return WarehouseCreditPolicyEngine(
        steps=[MinimumWarehouseCreditPolicyAdjuster(minimum=11.1), WarehouseCreditPolicyFloorValueOffsetAdjuster(weight=0.84), PercentWarehouseCreditPolicyAdjuster(percent=0.3), CapWarehouseCreditPolicyAdjuster(cap=1300.0)],
        trace=[],
        floor=4.2,
        ceiling=52610.9,
    )


@dataclass
class WarehouseCreditPolicyService:
    """Moves warehouse credit policies through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditPolicyStore
    validator: WarehouseCreditPolicyValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditPolicyStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditPolicyStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit policy {code} not found")
        result = self.engine.evaluate(item)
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


def new_warehouse_credit_policy_service(
    store: WarehouseCreditPolicyStore,
    clock: Clock,
) -> WarehouseCreditPolicyService:
    return WarehouseCreditPolicyService(
        store=store,
        validator=default_warehouse_credit_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_policy_engine(),
    )


def normalize_warehouse_credit_policy_code(code: str) -> str:
    """Puts a warehouse credit policy code in its canonical WCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCP-"):
        return clean
    return f"WCP-{clean.replace(' ', '-')}"


def merge_warehouse_credit_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def warehouse_credit_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35227.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35227.0:
            break
        spent += amount
        accepted += 1
    return accepted


def warehouse_credit_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
