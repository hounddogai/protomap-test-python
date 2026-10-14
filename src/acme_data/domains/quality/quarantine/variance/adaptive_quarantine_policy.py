"""Adaptive quarantine policies: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveQuarantinePolicyStatus(StrEnum):
    """Where a adaptive quarantine policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveQuarantinePolicy:
    """A adaptive quarantine policy. Its code is unique within a tenant."""

    code: str
    label: str
    owner_team: str
    capacity: int
    priority: int
    status: AdaptiveQuarantinePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQuarantinePolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQuarantinePolicyStatus) -> bool:
        match self.status:
            case AdaptiveQuarantinePolicyStatus.OPEN:
                return next_ == AdaptiveQuarantinePolicyStatus.REOPENED
            case AdaptiveQuarantinePolicyStatus.IN_REVIEW:
                match next_:
                    case AdaptiveQuarantinePolicyStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveQuarantinePolicyStatus.RESOLVED:
                return next_ == AdaptiveQuarantinePolicyStatus.REOPENED or next_ == AdaptiveQuarantinePolicyStatus.ARCHIVED
            case AdaptiveQuarantinePolicyStatus.REOPENED:
                match next_:
                    case AdaptiveQuarantinePolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveQuarantinePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive quarantine policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(float(self.priority) - float(self.capacity), 2)

    def copy(self) -> AdaptiveQuarantinePolicy:
        return AdaptiveQuarantinePolicy(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            capacity=self.capacity,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_quarantine_policy(code: str, label: str) -> AdaptiveQuarantinePolicy:
    """Starts a adaptive quarantine policy in status open."""
    return AdaptiveQuarantinePolicy(
        code=code,
        label=label,
        owner_team="",
        capacity=0,
        priority=0,
        status=AdaptiveQuarantinePolicyStatus.OPEN,
    )


class AdaptiveQuarantinePolicyRule(Protocol):
    """A rule a adaptive quarantine policy must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQuarantinePolicy) -> list[str]: ...


@dataclass
class AdaptiveQuarantinePolicyLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveQuarantinePolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQuarantinePolicyAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveQuarantinePolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class AdaptiveQuarantinePolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AdaptiveQuarantinePolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQuarantinePolicyRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveQuarantinePolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQuarantinePolicyValidator:
    """Runs every rule of a adaptive quarantine policy."""

    rules: list[AdaptiveQuarantinePolicyRule]

    def validate(self, item: AdaptiveQuarantinePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveQuarantinePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQuarantinePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_quarantine_policy_validator() -> AdaptiveQuarantinePolicyValidator:
    return AdaptiveQuarantinePolicyValidator(
        rules=[AdaptiveQuarantinePolicyLabelLengthRule(max_length=32), AdaptiveQuarantinePolicyAllowedLabelRule(allowed=["weighted"]), AdaptiveQuarantinePolicyOwnerTeamLengthRule(max_length=32), AdaptiveQuarantinePolicyRequiredLabelRule(message="adaptive quarantine policy needs this field")],
    )


class AdaptiveQuarantinePolicyStore(Protocol):
    """Keeps adaptive quarantine policies by code."""

    def find(self, code: str) -> AdaptiveQuarantinePolicy | None: ...

    def save(self, item: AdaptiveQuarantinePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveQuarantinePolicy]: ...


@dataclass
class MemoryAdaptiveQuarantinePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveQuarantinePolicy]
    order: list[str]

    def find(self, code: str) -> AdaptiveQuarantinePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveQuarantinePolicy) -> None:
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

    def list(self) -> list[AdaptiveQuarantinePolicy]:
        out: list[AdaptiveQuarantinePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_quarantine_policy_store() -> AdaptiveQuarantinePolicyStore:
    return MemoryAdaptiveQuarantinePolicyStore(items={}, order=[])


@dataclass
class CachedAdaptiveQuarantinePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveQuarantinePolicyStore
    entries: dict[str, AdaptiveQuarantinePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveQuarantinePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveQuarantinePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveQuarantinePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveQuarantinePolicy]:
        return self.inner.list()


def new_cached_adaptive_quarantine_policy_store(
    inner: MemoryAdaptiveQuarantinePolicyStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveQuarantinePolicyStore:
    return CachedAdaptiveQuarantinePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveQuarantinePolicyQuery:
    """Selects adaptive quarantine policies. Empty fields match all."""

    owner_team: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveQuarantinePolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveQuarantinePolicy]) -> list[AdaptiveQuarantinePolicy]:
        matched: list[AdaptiveQuarantinePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_quarantine_policies(
    store: AdaptiveQuarantinePolicyStore,
    query: AdaptiveQuarantinePolicyQuery,
) -> list[AdaptiveQuarantinePolicy]:
    return query.apply(store.list())


class AdaptiveQuarantinePolicyFactor(Protocol):
    """One step of the adaptive quarantine policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQuarantinePolicy, value: float) -> float: ...


@dataclass
class MinimumAdaptiveQuarantinePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveQuarantinePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveQuarantinePolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveQuarantinePolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamAdaptiveQuarantinePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AdaptiveQuarantinePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveQuarantinePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveQuarantinePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveQuarantinePolicyEngine:
    """Runs the adaptive quarantine policy steps in order and keeps a trace of each."""

    steps: list[AdaptiveQuarantinePolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveQuarantinePolicy) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[AdaptiveQuarantinePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_quarantine_policy_engine(flags: Registry) -> AdaptiveQuarantinePolicyEngine:
    return AdaptiveQuarantinePolicyEngine(
        steps=[MinimumAdaptiveQuarantinePolicyAdjuster(minimum=34.1), FlaggedAdaptiveQuarantinePolicyAdjuster(flags=flags, flag="adaptive-quarantine-policy-regional", percent=-4.0), OwnerTeamAdaptiveQuarantinePolicyAdjuster(factors={"retail": 0.71, "east": 1.06}), TieredAdaptiveQuarantinePolicyAdjuster(bounds=[1046.0, 9299.0], rates=[1.13, 1.09])],
        trace=[],
        floor=3.9,
        ceiling=38893.7,
    )


@dataclass
class AdaptiveQuarantinePolicyView:
    """How screens and exports show a adaptive quarantine policy."""

    code: str
    label_text: str
    owner_team_text: str
    capacity_text: str
    priority: str
    status_label: str


def to_adaptive_quarantine_policy_view(item: AdaptiveQuarantinePolicy) -> AdaptiveQuarantinePolicyView:
    return AdaptiveQuarantinePolicyView(
        code=item.code,
        label_text=truncate(item.label, 80),
        owner_team_text=item.owner_team,
        capacity_text=str(item.capacity),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_quarantine_policy_views(
    items: list[AdaptiveQuarantinePolicy],
) -> list[AdaptiveQuarantinePolicyView]:
    views: list[AdaptiveQuarantinePolicyView] = []
    for item in items:
        views.append(to_adaptive_quarantine_policy_view(item))
    return views


def sum_adaptive_quarantine_policy_view(view: AdaptiveQuarantinePolicyView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_priority = int(view.priority)
    return float(parsed_capacity) + float(parsed_priority)


def adaptive_quarantine_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def adaptive_quarantine_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55032.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55032.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_quarantine_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_quarantine_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
