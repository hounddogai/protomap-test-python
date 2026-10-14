"""Pending expectation groups: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingExpectationGroupStatus(StrEnum):
    """Where a pending expectation group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingExpectationGroup:
    """A pending expectation group as the expectation team keeps it."""

    code: str
    label: str
    feature_name: str
    priority: int
    retries: int
    title: str
    status: PendingExpectationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExpectationGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingExpectationGroupStatus) -> bool:
        match self.status:
            case PendingExpectationGroupStatus.REQUESTED:
                return next_ == PendingExpectationGroupStatus.REVOKED
            case PendingExpectationGroupStatus.GRANTED:
                match next_:
                    case PendingExpectationGroupStatus.REVOKED:
                        return True
                return False
            case PendingExpectationGroupStatus.REVOKED:
                match next_:
                    case PendingExpectationGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingExpectationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending expectation group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.retries) + float(self.priority), 2)

    def copy(self) -> PendingExpectationGroup:
        return PendingExpectationGroup(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            priority=self.priority,
            retries=self.retries,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_expectation_group(code: str, label: str) -> PendingExpectationGroup:
    """Starts a pending expectation group in status requested."""
    return PendingExpectationGroup(
        code=code,
        label=label,
        feature_name="",
        priority=0,
        retries=0,
        title="",
        status=PendingExpectationGroupStatus.REQUESTED,
    )


class PendingExpectationGroupRule(Protocol):
    """A rule a pending expectation group must pass. Check returns its problems, or none."""

    def check(self, item: PendingExpectationGroup) -> list[str]: ...


@dataclass
class PendingExpectationGroupTitleLengthRule:
    max_length: int

    def check(self, item: PendingExpectationGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingExpectationGroupPriorityRangeRule:
    min: int
    max: int

    def check(self, item: PendingExpectationGroup) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class PendingExpectationGroupRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PendingExpectationGroup) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingExpectationGroupRequiredCodeRule:
    message: str

    def check(self, item: PendingExpectationGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExpectationGroupRequiredTitleRule:
    message: str

    def check(self, item: PendingExpectationGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExpectationGroupFeatureNameLengthRule:
    max_length: int

    def check(self, item: PendingExpectationGroup) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingExpectationGroupValidator:
    """Runs every rule of a pending expectation group."""

    rules: list[PendingExpectationGroupRule]

    def validate(self, item: PendingExpectationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingExpectationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingExpectationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_expectation_group_validator() -> PendingExpectationGroupValidator:
    return PendingExpectationGroupValidator(
        rules=[PendingExpectationGroupTitleLengthRule(max_length=1000), PendingExpectationGroupPriorityRangeRule(min=64, max=255), PendingExpectationGroupRetriesRangeRule(min=32, max=255), PendingExpectationGroupRequiredCodeRule(message="pending expectation group needs an entry"), PendingExpectationGroupRequiredTitleRule(message="pending expectation group needs a value"), PendingExpectationGroupFeatureNameLengthRule(max_length=64)],
    )


class PendingExpectationGroupStore(Protocol):
    """Keeps pending expectation groups by code."""

    def find(self, code: str) -> PendingExpectationGroup | None: ...

    def save(self, item: PendingExpectationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExpectationGroup]: ...


@dataclass
class MemoryPendingExpectationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExpectationGroup]
    order: list[str]

    def find(self, code: str) -> PendingExpectationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExpectationGroup) -> None:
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

    def list(self) -> list[PendingExpectationGroup]:
        out: list[PendingExpectationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_expectation_group_store() -> PendingExpectationGroupStore:
    return MemoryPendingExpectationGroupStore(items={}, order=[])


@dataclass
class CachedPendingExpectationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExpectationGroupStore
    entries: dict[str, PendingExpectationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExpectationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExpectationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExpectationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExpectationGroup]:
        return self.inner.list()


def new_cached_pending_expectation_group_store(
    inner: MemoryPendingExpectationGroupStore,
    ttl: int,
    clock: Clock,
) -> PendingExpectationGroupStore:
    return CachedPendingExpectationGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExpectationGroupQuery:
    """Selects pending expectation groups. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExpectationGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExpectationGroup]) -> list[PendingExpectationGroup]:
        matched: list[PendingExpectationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_expectation_groups(
    store: PendingExpectationGroupStore,
    query: PendingExpectationGroupQuery,
) -> list[PendingExpectationGroup]:
    return query.apply(store.list())


class PendingExpectationGroupFactor(Protocol):
    """One step of the pending expectation group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingExpectationGroup, value: float) -> float: ...


@dataclass
class FlaggedPendingExpectationGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingExpectationGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingExpectationGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingExpectationGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPendingExpectationGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingExpectationGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelPendingExpectationGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingExpectationGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingExpectationGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingExpectationGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingExpectationGroupEngine:
    """Runs the pending expectation group steps in order and keeps a trace of each."""

    steps: list[PendingExpectationGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingExpectationGroup) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[PendingExpectationGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_expectation_group_engine(flags: Registry) -> PendingExpectationGroupEngine:
    return PendingExpectationGroupEngine(
        steps=[FlaggedPendingExpectationGroupAdjuster(flags=flags, flag="pending-expectation-group-tiered", percent=-8.4), RoundingPendingExpectationGroupAdjuster(step=0.1), TieredPendingExpectationGroupAdjuster(bounds=[4070.0, 9247.0, 9765.0], rates=[1.19, 1.07, 0.94]), LabelPendingExpectationGroupAdjuster(factors={"west": 1.18}), PercentPendingExpectationGroupAdjuster(percent=-9.3)],
        trace=[],
        floor=0.2,
        ceiling=40754.6,
    )


def normalize_pending_expectation_group_code(code: str) -> str:
    """Puts a pending expectation group code in its canonical PEG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEG-"):
        return clean
    return f"PEG-{clean.replace(' ', '-')}"


def classify_pending_expectation_group(score: float) -> str:
    """Names the band a pending expectation group score falls in."""
    if score < 19.4:
        return "elevated"
    if score < 21.4:
        return "low"
    if score < 70.8:
        return "high"
    if score < 82.4:
        return "critical"
    return "medium"


def probe_pending_expectation_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-expectation-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
