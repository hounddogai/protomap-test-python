"""Lenient budget profiles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientBudgetProfileStatus(StrEnum):
    """Where a lenient budget profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientBudgetProfile:
    """A lenient budget profile as the budget team keeps it."""

    code: str
    label: str
    column: str
    floor_value: float
    job_id: str
    threshold: float
    description: str
    partition: str
    null_ratio: float
    unit: str
    status: LenientBudgetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientBudgetProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientBudgetProfileStatus) -> bool:
        match self.status:
            case LenientBudgetProfileStatus.PROPOSED:
                match next_:
                    case LenientBudgetProfileStatus.APPROVED | LenientBudgetProfileStatus.REJECTED:
                        return True
                return False
            case LenientBudgetProfileStatus.APPROVED:
                match next_:
                    case LenientBudgetProfileStatus.WITHDRAWN:
                        return True
                return False
            case LenientBudgetProfileStatus.REJECTED:
                return next_ == LenientBudgetProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientBudgetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient budget profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient budget profile'} {self.code}"

    def effective_value(self) -> float:
        return round(self.threshold * self.null_ratio, 2)

    def copy(self) -> LenientBudgetProfile:
        return LenientBudgetProfile(
            code=self.code,
            label=self.label,
            column=self.column,
            floor_value=self.floor_value,
            job_id=self.job_id,
            threshold=self.threshold,
            description=self.description,
            partition=self.partition,
            null_ratio=self.null_ratio,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_budget_profile(code: str, label: str) -> LenientBudgetProfile:
    """Starts a lenient budget profile in status proposed."""
    return LenientBudgetProfile(
        code=code,
        label=label,
        column="",
        floor_value=0.0,
        job_id="",
        threshold=0.0,
        description="",
        partition="",
        null_ratio=0.0,
        unit="",
        status=LenientBudgetProfileStatus.PROPOSED,
    )


class LenientBudgetProfileRule(Protocol):
    """A rule a lenient budget profile must pass. Check returns its problems, or none."""

    def check(self, item: LenientBudgetProfile) -> list[str]: ...


@dataclass
class LenientBudgetProfileRequiredColumnRule:
    message: str

    def check(self, item: LenientBudgetProfile) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetProfileRequiredLabelRule:
    message: str

    def check(self, item: LenientBudgetProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetProfileColumnLengthRule:
    max_length: int

    def check(self, item: LenientBudgetProfile) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBudgetProfileRequiredJobIdRule:
    message: str

    def check(self, item: LenientBudgetProfile) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetProfileThresholdRangeRule:
    min: float
    max: float

    def check(self, item: LenientBudgetProfile) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class LenientBudgetProfileRequiredCodeRule:
    message: str

    def check(self, item: LenientBudgetProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetProfileValidator:
    """Runs every rule of a lenient budget profile."""

    rules: list[LenientBudgetProfileRule]

    def validate(self, item: LenientBudgetProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientBudgetProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientBudgetProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_budget_profile_validator() -> LenientBudgetProfileValidator:
    return LenientBudgetProfileValidator(
        rules=[LenientBudgetProfileRequiredColumnRule(message="lenient budget profile needs an entry"), LenientBudgetProfileRequiredLabelRule(message="lenient budget profile needs this field"), LenientBudgetProfileColumnLengthRule(max_length=64), LenientBudgetProfileRequiredJobIdRule(message="lenient budget profile needs this field"), LenientBudgetProfileThresholdRangeRule(min=9.5, max=4539.9), LenientBudgetProfileRequiredCodeRule(message="lenient budget profile needs this field")],
    )


class LenientBudgetProfileStore(Protocol):
    """Keeps lenient budget profiles by code."""

    def find(self, code: str) -> LenientBudgetProfile | None: ...

    def save(self, item: LenientBudgetProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientBudgetProfile]: ...


@dataclass
class MemoryLenientBudgetProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientBudgetProfile]
    order: list[str]

    def find(self, code: str) -> LenientBudgetProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientBudgetProfile) -> None:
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

    def list(self) -> list[LenientBudgetProfile]:
        out: list[LenientBudgetProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_budget_profile_store() -> LenientBudgetProfileStore:
    return MemoryLenientBudgetProfileStore(items={}, order=[])


@dataclass
class CachedLenientBudgetProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientBudgetProfileStore
    entries: dict[str, LenientBudgetProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientBudgetProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientBudgetProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientBudgetProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientBudgetProfile]:
        return self.inner.list()


def new_cached_lenient_budget_profile_store(
    inner: MemoryLenientBudgetProfileStore,
    ttl: int,
    clock: Clock,
) -> LenientBudgetProfileStore:
    return CachedLenientBudgetProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientBudgetProfileQuery:
    """Selects lenient budget profiles. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientBudgetProfile) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientBudgetProfile]) -> list[LenientBudgetProfile]:
        matched: list[LenientBudgetProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_budget_profiles(
    store: LenientBudgetProfileStore,
    query: LenientBudgetProfileQuery,
) -> list[LenientBudgetProfile]:
    return query.apply(store.list())


class LenientBudgetProfileModifier(Protocol):
    """One step of the lenient budget profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientBudgetProfile, value: float) -> float: ...


@dataclass
class TieredLenientBudgetProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientBudgetProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientBudgetProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientBudgetProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientBudgetProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientBudgetProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientBudgetProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientBudgetProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientBudgetProfileEngine:
    """Runs the lenient budget profile steps in order and keeps a trace of each."""

    steps: list[LenientBudgetProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientBudgetProfile) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientBudgetProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_budget_profile_engine(flags: Registry) -> LenientBudgetProfileEngine:
    return LenientBudgetProfileEngine(
        steps=[TieredLenientBudgetProfileAdjuster(bounds=[3513.0, 6368.0, 9403.0], rates=[0.81, 0.91, 0.84]), FlaggedLenientBudgetProfileAdjuster(flags=flags, flag="lenient-budget-profile-strict", percent=-6.9), RoundingLenientBudgetProfileAdjuster(step=0.5), MinimumLenientBudgetProfileAdjuster(minimum=32.3)],
        trace=[],
        floor=1.7,
        ceiling=62051.9,
    )


@dataclass
class LenientBudgetProfileWorkflow:
    """Moves lenient budget profiles through their life cycle and keeps a journal of what it did."""

    store: LenientBudgetProfileStore
    validator: LenientBudgetProfileValidator
    clock: Clock
    journal: list[str]
    engine: LenientBudgetProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient budget profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientBudgetProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient budget profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientBudgetProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient budget profile {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_budget_profile_workflow(
    store: LenientBudgetProfileStore,
    clock: Clock,
    flags: Registry,
) -> LenientBudgetProfileWorkflow:
    return LenientBudgetProfileWorkflow(
        store=store,
        validator=default_lenient_budget_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_budget_profile_engine(flags),
    )


def probe_lenient_budget_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-budget-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_lenient_budget_profile(score: float) -> str:
    """Names the band a lenient budget profile score falls in."""
    if score < 39.7:
        return "low"
    if score < 47.8:
        return "high"
    return "critical"


def merge_lenient_budget_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
