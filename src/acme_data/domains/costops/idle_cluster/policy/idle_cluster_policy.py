"""Idle cluster policies: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterPolicyStatus(StrEnum):
    """Where a idle cluster policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterPolicy:
    """A idle cluster policy. Its code is unique within a tenant."""

    code: str
    name: str
    title: str
    feature_name: str
    partition: str
    quantity: int
    status: IdleClusterPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterPolicyStatus) -> bool:
        match self.status:
            case IdleClusterPolicyStatus.OPEN:
                match next_:
                    case IdleClusterPolicyStatus.RESOLVED | IdleClusterPolicyStatus.REOPENED:
                        return True
                return False
            case IdleClusterPolicyStatus.IN_REVIEW:
                return next_ == IdleClusterPolicyStatus.REOPENED
            case IdleClusterPolicyStatus.RESOLVED:
                return next_ == IdleClusterPolicyStatus.REOPENED or next_ == IdleClusterPolicyStatus.ARCHIVED
            case IdleClusterPolicyStatus.REOPENED:
                return next_ == IdleClusterPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: IdleClusterPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> IdleClusterPolicy:
        return IdleClusterPolicy(
            code=self.code,
            name=self.name,
            title=self.title,
            feature_name=self.feature_name,
            partition=self.partition,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_idle_cluster_policy(code: str, name: str) -> IdleClusterPolicy:
    """Starts a idle cluster policy in status open."""
    return IdleClusterPolicy(
        code=code,
        name=name,
        title="",
        feature_name="",
        partition="",
        quantity=0,
        status=IdleClusterPolicyStatus.OPEN,
    )


class IdleClusterPolicyRule(Protocol):
    """A rule a idle cluster policy must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterPolicy) -> list[str]: ...


@dataclass
class IdleClusterPolicyRequiredNameRule:
    message: str

    def check(self, item: IdleClusterPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterPolicyQuantityRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterPolicy) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterPolicyCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterPolicyRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterPolicyAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: IdleClusterPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is unknown"]
        return []


@dataclass
class IdleClusterPolicyTitleLengthRule:
    max_length: int

    def check(self, item: IdleClusterPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterPolicyValidator:
    """Runs every rule of a idle cluster policy."""

    rules: list[IdleClusterPolicyRule]

    def validate(self, item: IdleClusterPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_policy_validator() -> IdleClusterPolicyValidator:
    return IdleClusterPolicyValidator(
        rules=[IdleClusterPolicyRequiredNameRule(message="idle cluster policy needs a value"), IdleClusterPolicyQuantityRangeRule(min=64, max=255), IdleClusterPolicyCodePrefixRule(prefix="REF"), IdleClusterPolicyRequiredCodeRule(message="idle cluster policy needs this field"), IdleClusterPolicyAllowedFeatureNameRule(allowed=[]), IdleClusterPolicyTitleLengthRule(max_length=1000)],
    )


class IdleClusterPolicyStore(Protocol):
    """Keeps idle cluster policies by code."""

    def find(self, code: str) -> IdleClusterPolicy | None: ...

    def save(self, item: IdleClusterPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterPolicy]: ...


@dataclass
class MemoryIdleClusterPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterPolicy]
    order: list[str]

    def find(self, code: str) -> IdleClusterPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterPolicy) -> None:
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

    def list(self) -> list[IdleClusterPolicy]:
        out: list[IdleClusterPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_policy_store() -> IdleClusterPolicyStore:
    return MemoryIdleClusterPolicyStore(items={}, order=[])


@dataclass
class CachedIdleClusterPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterPolicyStore
    entries: dict[str, IdleClusterPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterPolicy]:
        return self.inner.list()


def new_cached_idle_cluster_policy_store(
    inner: MemoryIdleClusterPolicyStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterPolicyStore:
    return CachedIdleClusterPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterPolicyQuery:
    """Selects idle cluster policies. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterPolicy]) -> list[IdleClusterPolicy]:
        matched: list[IdleClusterPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_policies(
    store: IdleClusterPolicyStore,
    query: IdleClusterPolicyQuery,
) -> list[IdleClusterPolicy]:
    return query.apply(store.list())


class IdleClusterPolicyStep(Protocol):
    """One step of the idle cluster policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterPolicy, value: float) -> float: ...


@dataclass
class NameIdleClusterPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: IdleClusterPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapIdleClusterPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentIdleClusterPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IdleClusterPolicyQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: IdleClusterPolicy, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredIdleClusterPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterPolicyEngine:
    """Runs the idle cluster policy steps in order and keeps a trace of each."""

    steps: list[IdleClusterPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterPolicy) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_policy_engine() -> IdleClusterPolicyEngine:
    return IdleClusterPolicyEngine(
        steps=[NameIdleClusterPolicyAdjuster(factors={"west": 1.11, "north": 0.87, "south": 1.29}), CapIdleClusterPolicyAdjuster(cap=26709.0), PercentIdleClusterPolicyAdjuster(percent=15.2), IdleClusterPolicyQuantityOffsetAdjuster(weight=0.93), TieredIdleClusterPolicyAdjuster(bounds=[2514.0, 6307.0, 6843.0, 9083.0], rates=[0.87, 0.95, 0.9, 0.85])],
        trace=[],
        floor=0.6,
        ceiling=45677.7,
    )


@dataclass
class IdleClusterPolicyView:
    """How screens and exports show a idle cluster policy."""

    code_text: str
    name: str
    title: str
    feature_name: str
    partition: str
    quantity: str
    status_label: str


def to_idle_cluster_policy_view(item: IdleClusterPolicy) -> IdleClusterPolicyView:
    return IdleClusterPolicyView(
        code_text=item.code,
        name=item.name,
        title=truncate(item.title, 64),
        feature_name=item.feature_name,
        partition=item.partition,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_policy_views(items: list[IdleClusterPolicy]) -> list[IdleClusterPolicyView]:
    views: list[IdleClusterPolicyView] = []
    for item in items:
        views.append(to_idle_cluster_policy_view(item))
    return views


def sum_idle_cluster_policy_view(view: IdleClusterPolicyView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class IdleClusterPolicyReport:
    """Totals of idle cluster policies by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_idle_cluster_policy_report(
    title: str,
    items: list[IdleClusterPolicy],
    clock: Clock,
) -> IdleClusterPolicyReport:
    groups: dict[str, list[IdleClusterPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return IdleClusterPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterPolicyDesk:
    """Moves idle cluster policies through their life cycle and keeps a journal of what it did."""

    store: IdleClusterPolicyStore
    validator: IdleClusterPolicyValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterPolicyStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterPolicyStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster policy {code} not found")
        result = self.engine.run(item)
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


def new_idle_cluster_policy_desk(store: IdleClusterPolicyStore, clock: Clock) -> IdleClusterPolicyDesk:
    return IdleClusterPolicyDesk(
        store=store,
        validator=default_idle_cluster_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_policy_engine(),
    )


def idle_cluster_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11985.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11985.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_idle_cluster_policy(score: float) -> str:
    """Names the band a idle cluster policy score falls in."""
    if score < 2.8:
        return "minimal"
    if score < 32.9:
        return "high"
    if score < 85.7:
        return "ok"
    return "critical"


def probe_idle_cluster_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_idle_cluster_policy_code(code: str) -> str:
    """Puts a idle cluster policy code in its canonical ICP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICP-"):
        return clean
    return f"ICP-{clean.replace(' ', '-')}"
