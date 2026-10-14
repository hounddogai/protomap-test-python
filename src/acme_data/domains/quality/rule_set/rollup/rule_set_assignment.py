"""Rule set assignments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RuleSetAssignmentStatus(StrEnum):
    """Where a rule set assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RuleSetAssignment:
    """One rule set assignment, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    version: int
    column: str
    status: RuleSetAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RuleSetAssignmentStatus) -> bool:
        match self.status:
            case RuleSetAssignmentStatus.DRAFT:
                match next_:
                    case RuleSetAssignmentStatus.PENDING | RuleSetAssignmentStatus.SUSPENDED:
                        return True
                return False
            case RuleSetAssignmentStatus.PENDING:
                return next_ == RuleSetAssignmentStatus.SUSPENDED
            case RuleSetAssignmentStatus.ACTIVE:
                match next_:
                    case RuleSetAssignmentStatus.SUSPENDED | RuleSetAssignmentStatus.CLOSED:
                        return True
                return False
            case RuleSetAssignmentStatus.SUSPENDED:
                return next_ == RuleSetAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: RuleSetAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.version) + float(self.freshness_hours), 2)

    def copy(self) -> RuleSetAssignment:
        return RuleSetAssignment(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            version=self.version,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_assignment(code: str, name: str) -> RuleSetAssignment:
    """Starts a rule set assignment in status draft."""
    return RuleSetAssignment(
        code=code,
        name=name,
        freshness_hours=0,
        version=0,
        column="",
        status=RuleSetAssignmentStatus.DRAFT,
    )


class RuleSetAssignmentRule(Protocol):
    """A rule a rule set assignment must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetAssignment) -> list[str]: ...


@dataclass
class RuleSetAssignmentColumnLengthRule:
    max_length: int

    def check(self, item: RuleSetAssignment) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetAssignmentRequiredColumnRule:
    message: str

    def check(self, item: RuleSetAssignment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetAssignmentAllowedColumnRule:
    allowed: list[str]

    def check(self, item: RuleSetAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is expired"]
        return []


@dataclass
class RuleSetAssignmentVersionRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetAssignment) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class RuleSetAssignmentNameLengthRule:
    max_length: int

    def check(self, item: RuleSetAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetAssignmentValidator:
    """Runs every rule of a rule set assignment."""

    rules: list[RuleSetAssignmentRule]

    def validate(self, item: RuleSetAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_assignment_validator() -> RuleSetAssignmentValidator:
    return RuleSetAssignmentValidator(
        rules=[RuleSetAssignmentColumnLengthRule(max_length=255), RuleSetAssignmentRequiredColumnRule(message="rule set assignment needs this field"), RuleSetAssignmentAllowedColumnRule(allowed=["global", "strict"]), RuleSetAssignmentVersionRangeRule(min=120, max=120), RuleSetAssignmentNameLengthRule(max_length=86400)],
    )


class RuleSetAssignmentStore(Protocol):
    """Keeps rule set assignments by code."""

    def find(self, code: str) -> RuleSetAssignment | None: ...

    def save(self, item: RuleSetAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetAssignment]: ...


@dataclass
class MemoryRuleSetAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetAssignment]
    order: list[str]

    def find(self, code: str) -> RuleSetAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetAssignment) -> None:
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

    def list(self) -> list[RuleSetAssignment]:
        out: list[RuleSetAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_assignment_store() -> RuleSetAssignmentStore:
    return MemoryRuleSetAssignmentStore(items={}, order=[])


@dataclass
class CachedRuleSetAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetAssignmentStore
    entries: dict[str, RuleSetAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetAssignment]:
        return self.inner.list()


def new_cached_rule_set_assignment_store(
    inner: MemoryRuleSetAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RuleSetAssignmentStore:
    return CachedRuleSetAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetAssignmentQuery:
    """Selects rule set assignments. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetAssignment]) -> list[RuleSetAssignment]:
        matched: list[RuleSetAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_assignments(
    store: RuleSetAssignmentStore,
    query: RuleSetAssignmentQuery,
) -> list[RuleSetAssignment]:
    return query.apply(store.list())


class RuleSetAssignmentFactor(Protocol):
    """One step of the rule set assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetAssignment, value: float) -> float: ...


@dataclass
class FlaggedRuleSetAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRuleSetAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRuleSetAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRuleSetAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRuleSetAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RuleSetAssignmentVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: RuleSetAssignment, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class RuleSetAssignmentEngine:
    """Runs the rule set assignment steps in order and keeps a trace of each."""

    steps: list[RuleSetAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RuleSetAssignment) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rule_set_assignment_engine(flags: Registry) -> RuleSetAssignmentEngine:
    return RuleSetAssignmentEngine(
        steps=[FlaggedRuleSetAssignmentAdjuster(flags=flags, flag="rule-set-assignment-regional", percent=5.6), CapRuleSetAssignmentAdjuster(cap=45849.0), MinimumRuleSetAssignmentAdjuster(minimum=16.6), RoundingRuleSetAssignmentAdjuster(step=5.0), TieredRuleSetAssignmentAdjuster(bounds=[2020.0, 3135.0], rates=[1.15, 0.81]), RuleSetAssignmentVersionOffsetAdjuster(weight=0.93)],
        trace=[],
        floor=3.7,
        ceiling=76149.1,
    )


@dataclass
class RuleSetAssignmentView:
    """How screens and exports show a rule set assignment."""

    code_text: str
    name: str
    freshness_hours: str
    version_text: str
    column: str
    status_label: str


def to_rule_set_assignment_view(item: RuleSetAssignment) -> RuleSetAssignmentView:
    return RuleSetAssignmentView(
        code_text=truncate(item.code, 80),
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        version_text=str(item.version),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_assignment_views(items: list[RuleSetAssignment]) -> list[RuleSetAssignmentView]:
    views: list[RuleSetAssignmentView] = []
    for item in items:
        views.append(to_rule_set_assignment_view(item))
    return views


def sum_rule_set_assignment_view(view: RuleSetAssignmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_version = int(view.version_text)
    return float(parsed_freshness_hours) + float(parsed_version)


def probe_rule_set_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rule_set_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
