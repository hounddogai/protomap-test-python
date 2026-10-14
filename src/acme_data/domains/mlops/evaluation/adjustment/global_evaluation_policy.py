"""Global evaluation policies: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalEvaluationPolicyStatus(StrEnum):
    """Where a global evaluation policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalEvaluationPolicy:
    """A global evaluation policy as the evaluation team keeps it."""

    code: str
    label: str
    ratio: float
    sample_rate: float
    name: str
    created_at: int
    expires_at: int
    retries: int
    unit: str
    weight: float
    title: str
    status: GlobalEvaluationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalEvaluationPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalEvaluationPolicyStatus) -> bool:
        match self.status:
            case GlobalEvaluationPolicyStatus.OPEN:
                match next_:
                    case GlobalEvaluationPolicyStatus.REOPENED:
                        return True
                return False
            case GlobalEvaluationPolicyStatus.IN_REVIEW:
                return next_ == GlobalEvaluationPolicyStatus.RESOLVED
            case GlobalEvaluationPolicyStatus.RESOLVED:
                match next_:
                    case GlobalEvaluationPolicyStatus.ARCHIVED:
                        return True
                return False
            case GlobalEvaluationPolicyStatus.REOPENED:
                match next_:
                    case GlobalEvaluationPolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalEvaluationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global evaluation policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(float(self.expires_at) * self.ratio, 2)

    def copy(self) -> GlobalEvaluationPolicy:
        return GlobalEvaluationPolicy(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            sample_rate=self.sample_rate,
            name=self.name,
            created_at=self.created_at,
            expires_at=self.expires_at,
            retries=self.retries,
            unit=self.unit,
            weight=self.weight,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_evaluation_policy(code: str, label: str) -> GlobalEvaluationPolicy:
    """Starts a global evaluation policy in status open."""
    return GlobalEvaluationPolicy(
        code=code,
        label=label,
        ratio=0.0,
        sample_rate=0.0,
        name="",
        created_at=0,
        expires_at=0,
        retries=0,
        unit="",
        weight=0.0,
        title="",
        status=GlobalEvaluationPolicyStatus.OPEN,
    )


class GlobalEvaluationPolicyRule(Protocol):
    """A rule a global evaluation policy must pass. Check returns its problems, or none."""

    def check(self, item: GlobalEvaluationPolicy) -> list[str]: ...


@dataclass
class GlobalEvaluationPolicyCodeLengthRule:
    max_length: int

    def check(self, item: GlobalEvaluationPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalEvaluationPolicyRequiredNameRule:
    message: str

    def check(self, item: GlobalEvaluationPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalEvaluationPolicyRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalEvaluationPolicy) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalEvaluationPolicyExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalEvaluationPolicy) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalEvaluationPolicyRequiredCodeRule:
    message: str

    def check(self, item: GlobalEvaluationPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalEvaluationPolicyNameLengthRule:
    max_length: int

    def check(self, item: GlobalEvaluationPolicy) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalEvaluationPolicyValidator:
    """Runs every rule of a global evaluation policy."""

    rules: list[GlobalEvaluationPolicyRule]

    def validate(self, item: GlobalEvaluationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalEvaluationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalEvaluationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_evaluation_policy_validator() -> GlobalEvaluationPolicyValidator:
    return GlobalEvaluationPolicyValidator(
        rules=[GlobalEvaluationPolicyCodeLengthRule(max_length=255), GlobalEvaluationPolicyRequiredNameRule(message="global evaluation policy needs an entry"), GlobalEvaluationPolicyRatioRangeRule(min=4.2, max=1862.6), GlobalEvaluationPolicyExpiresAtRangeRule(min=64, max=80), GlobalEvaluationPolicyRequiredCodeRule(message="global evaluation policy needs this field"), GlobalEvaluationPolicyNameLengthRule(max_length=1000)],
    )


class GlobalEvaluationPolicyStore(Protocol):
    """Keeps global evaluation policies by code."""

    def find(self, code: str) -> GlobalEvaluationPolicy | None: ...

    def save(self, item: GlobalEvaluationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalEvaluationPolicy]: ...


@dataclass
class MemoryGlobalEvaluationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalEvaluationPolicy]
    order: list[str]

    def find(self, code: str) -> GlobalEvaluationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalEvaluationPolicy) -> None:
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

    def list(self) -> list[GlobalEvaluationPolicy]:
        out: list[GlobalEvaluationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_evaluation_policy_store() -> GlobalEvaluationPolicyStore:
    return MemoryGlobalEvaluationPolicyStore(items={}, order=[])


@dataclass
class CachedGlobalEvaluationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalEvaluationPolicyStore
    entries: dict[str, GlobalEvaluationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalEvaluationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalEvaluationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalEvaluationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalEvaluationPolicy]:
        return self.inner.list()


def new_cached_global_evaluation_policy_store(
    inner: MemoryGlobalEvaluationPolicyStore,
    ttl: int,
    clock: Clock,
) -> GlobalEvaluationPolicyStore:
    return CachedGlobalEvaluationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalEvaluationPolicyQuery:
    """Selects global evaluation policies. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalEvaluationPolicy) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalEvaluationPolicy]) -> list[GlobalEvaluationPolicy]:
        matched: list[GlobalEvaluationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_evaluation_policies(
    store: GlobalEvaluationPolicyStore,
    query: GlobalEvaluationPolicyQuery,
) -> list[GlobalEvaluationPolicy]:
    return query.apply(store.list())


class GlobalEvaluationPolicyAdjuster(Protocol):
    """One step of the global evaluation policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalEvaluationPolicy, value: float) -> float: ...


@dataclass
class PercentGlobalEvaluationPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalEvaluationPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalEvaluationPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalEvaluationPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalEvaluationPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalEvaluationPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalEvaluationPolicyEngine:
    """Runs the global evaluation policy steps in order and keeps a trace of each."""

    steps: list[GlobalEvaluationPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalEvaluationPolicy) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalEvaluationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_evaluation_policy_engine() -> GlobalEvaluationPolicyEngine:
    return GlobalEvaluationPolicyEngine(
        steps=[PercentGlobalEvaluationPolicyAdjuster(percent=9.3), TieredGlobalEvaluationPolicyAdjuster(bounds=[639.0, 682.0, 9308.0], rates=[1.06, 1.15, 1.07]), RoundingGlobalEvaluationPolicyAdjuster(step=5.0)],
        trace=[],
        floor=0.6,
        ceiling=43742.8,
    )


@dataclass
class GlobalEvaluationPolicyReport:
    """Totals of global evaluation policies by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_global_evaluation_policy_report(
    title: str,
    items: list[GlobalEvaluationPolicy],
    clock: Clock,
) -> GlobalEvaluationPolicyReport:
    groups: dict[str, list[GlobalEvaluationPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalEvaluationPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return GlobalEvaluationPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_evaluation_policy_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_global_evaluation_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-evaluation-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_evaluation_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81104.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81104.0:
            break
        spent += amount
        accepted += 1
    return accepted
