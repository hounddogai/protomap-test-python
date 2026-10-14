"""Strict join path profiles: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.budget.strict_join_path_budget import StrictJoinPathBudget
from acme_data.domains.semantic.join_path.budget.strict_join_path_cycle import normalize_strict_join_path_cycle_code
from acme_data.domains.semantic.view.window.batched_view_window import BatchedViewWindow
from acme_data.domains.semantic.view.window.weighted_view_plan import normalize_weighted_view_plan_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StrictJoinPathProfileStatus(StrEnum):
    """Where a strict join path profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictJoinPathProfile:
    """A strict join path profile. Its code is unique within a tenant."""

    code: str
    label: str
    rate: float
    column: str
    batch_size: int
    schema_version: int
    owner_id: str
    status: StrictJoinPathProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictJoinPathProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictJoinPathProfileStatus) -> bool:
        match self.status:
            case StrictJoinPathProfileStatus.IDLE:
                return next_ == StrictJoinPathProfileStatus.READY
            case StrictJoinPathProfileStatus.WARMING:
                return next_ == StrictJoinPathProfileStatus.READY
            case StrictJoinPathProfileStatus.READY:
                return next_ == StrictJoinPathProfileStatus.DRAINING or next_ == StrictJoinPathProfileStatus.STOPPED
            case StrictJoinPathProfileStatus.DRAINING:
                match next_:
                    case StrictJoinPathProfileStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictJoinPathProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict join path profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'strict join path profile'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.batch_size) + self.rate, 2)

    def copy(self) -> StrictJoinPathProfile:
        return StrictJoinPathProfile(
            code=self.code,
            label=self.label,
            rate=self.rate,
            column=self.column,
            batch_size=self.batch_size,
            schema_version=self.schema_version,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_join_path_profile(code: str, label: str) -> StrictJoinPathProfile:
    """Starts a strict join path profile in status idle."""
    return StrictJoinPathProfile(
        code=code,
        label=label,
        rate=0.0,
        column="",
        batch_size=0,
        schema_version=0,
        owner_id="",
        status=StrictJoinPathProfileStatus.IDLE,
    )


class StrictJoinPathProfileRule(Protocol):
    """A rule a strict join path profile must pass. Check returns its problems, or none."""

    def check(self, item: StrictJoinPathProfile) -> list[str]: ...


@dataclass
class StrictJoinPathProfileCodePrefixRule:
    prefix: str

    def check(self, item: StrictJoinPathProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictJoinPathProfileRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictJoinPathProfile) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictJoinPathProfileRequiredColumnRule:
    message: str

    def check(self, item: StrictJoinPathProfile) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictJoinPathProfileAllowedColumnRule:
    allowed: list[str]

    def check(self, item: StrictJoinPathProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is duplicated"]
        return []


@dataclass
class StrictJoinPathProfileRequiredOwnerIdRule:
    message: str

    def check(self, item: StrictJoinPathProfile) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictJoinPathProfileValidator:
    """Runs every rule of a strict join path profile."""

    rules: list[StrictJoinPathProfileRule]

    def validate(self, item: StrictJoinPathProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictJoinPathProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictJoinPathProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_join_path_profile_validator() -> StrictJoinPathProfileValidator:
    return StrictJoinPathProfileValidator(
        rules=[StrictJoinPathProfileCodePrefixRule(prefix="ACM"), StrictJoinPathProfileRateRangeRule(min=6.5, max=4490.1), StrictJoinPathProfileRequiredColumnRule(message="strict join path profile needs this field"), StrictJoinPathProfileAllowedColumnRule(allowed=["lenient", "scheduled"]), StrictJoinPathProfileRequiredOwnerIdRule(message="strict join path profile needs a value")],
    )


class StrictJoinPathProfileStore(Protocol):
    """Keeps strict join path profiles by code."""

    def find(self, code: str) -> StrictJoinPathProfile | None: ...

    def save(self, item: StrictJoinPathProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictJoinPathProfile]: ...


@dataclass
class MemoryStrictJoinPathProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictJoinPathProfile]
    order: list[str]

    def find(self, code: str) -> StrictJoinPathProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictJoinPathProfile) -> None:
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

    def list(self) -> list[StrictJoinPathProfile]:
        out: list[StrictJoinPathProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_join_path_profile_store() -> StrictJoinPathProfileStore:
    return MemoryStrictJoinPathProfileStore(items={}, order=[])


@dataclass
class CachedStrictJoinPathProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictJoinPathProfileStore
    entries: dict[str, StrictJoinPathProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictJoinPathProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictJoinPathProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictJoinPathProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictJoinPathProfile]:
        return self.inner.list()


def new_cached_strict_join_path_profile_store(
    inner: MemoryStrictJoinPathProfileStore,
    ttl: int,
    clock: Clock,
) -> StrictJoinPathProfileStore:
    return CachedStrictJoinPathProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictJoinPathProfileQuery:
    """Selects strict join path profiles. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictJoinPathProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictJoinPathProfile]) -> list[StrictJoinPathProfile]:
        matched: list[StrictJoinPathProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_join_path_profiles(
    store: StrictJoinPathProfileStore,
    query: StrictJoinPathProfileQuery,
) -> list[StrictJoinPathProfile]:
    return query.apply(store.list())


class StrictJoinPathProfileStep(Protocol):
    """One step of the strict join path profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictJoinPathProfile, value: float) -> float: ...


@dataclass
class RoundingStrictJoinPathProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictJoinPathProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelStrictJoinPathProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictJoinPathProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictJoinPathProfileBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: StrictJoinPathProfile, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CapStrictJoinPathProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictJoinPathProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictJoinPathProfileEngine:
    """Runs the strict join path profile steps in order and keeps a trace of each."""

    steps: list[StrictJoinPathProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictJoinPathProfile) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[StrictJoinPathProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_join_path_profile_engine() -> StrictJoinPathProfileEngine:
    return StrictJoinPathProfileEngine(
        steps=[RoundingStrictJoinPathProfileAdjuster(step=0.05), LabelStrictJoinPathProfileAdjuster(factors={"online": 0.8}), StrictJoinPathProfileBatchSizeOffsetAdjuster(weight=0.98), CapStrictJoinPathProfileAdjuster(cap=1096.0)],
        trace=[],
        floor=0.6,
        ceiling=42473.6,
    )


@dataclass
class StrictJoinPathProfileDesk:
    """Moves strict join path profiles through their life cycle and keeps a journal of what it did."""

    store: StrictJoinPathProfileStore
    validator: StrictJoinPathProfileValidator
    clock: Clock
    journal: list[str]
    engine: StrictJoinPathProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict join path profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictJoinPathProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict join path profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictJoinPathProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict join path profile {code} not found")
        result = self.engine.compute(item)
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


def new_strict_join_path_profile_desk(store: StrictJoinPathProfileStore, clock: Clock) -> StrictJoinPathProfileDesk:
    return StrictJoinPathProfileDesk(
        store=store,
        validator=default_strict_join_path_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_join_path_profile_engine(),
    )


def strict_join_path_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def strict_join_path_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_strict_join_path_profile(score: float) -> str:
    """Names the band a strict join path profile score falls in."""
    if score < 18.7:
        return "watch"
    if score < 58.6:
        return "critical"
    if score < 69.1:
        return "low"
    return "elevated"


def merge_strict_join_path_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_strict_join_path_budgets_for_profile(items: list[StrictJoinPathBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_join_path_profiles_from_budget(items: list[StrictJoinPathBudget]) -> list[StrictJoinPathProfile]:
    out: list[StrictJoinPathProfile] = []
    for item in items:
        derived = new_strict_join_path_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_strict_join_path_profile(item: StrictJoinPathProfile) -> str:
    return normalize_strict_join_path_cycle_code(item.code)


def summarize_batched_view_windows_for_profile(items: list[BatchedViewWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_join_path_profiles_from_window(items: list[BatchedViewWindow]) -> list[StrictJoinPathProfile]:
    out: list[StrictJoinPathProfile] = []
    for item in items:
        derived = new_strict_join_path_profile(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_strict_join_path_profile(item: StrictJoinPathProfile) -> str:
    return normalize_weighted_view_plan_code(item.code)
