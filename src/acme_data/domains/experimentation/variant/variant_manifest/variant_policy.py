"""Variant policies: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class VariantPolicyStatus(StrEnum):
    """Where a variant policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class VariantPolicy:
    """One variant policy, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    updated_at: int
    channel: str
    cost: float
    title: str
    active: bool
    pinned: bool
    feature_name: str
    grace_days: int
    status: VariantPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: VariantPolicyStatus) -> bool:
        match self.status:
            case VariantPolicyStatus.DRAFT:
                match next_:
                    case VariantPolicyStatus.ACTIVE:
                        return True
                return False
            case VariantPolicyStatus.PENDING:
                return next_ == VariantPolicyStatus.CLOSED
            case VariantPolicyStatus.ACTIVE:
                match next_:
                    case VariantPolicyStatus.SUSPENDED:
                        return True
                return False
            case VariantPolicyStatus.SUSPENDED:
                match next_:
                    case VariantPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_volume(self) -> float:
        return round(float(self.grace_days) + self.cost, 2)

    def copy(self) -> VariantPolicy:
        return VariantPolicy(
            code=self.code,
            name=self.name,
            discount=self.discount,
            updated_at=self.updated_at,
            channel=self.channel,
            cost=self.cost,
            title=self.title,
            active=self.active,
            pinned=self.pinned,
            feature_name=self.feature_name,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_variant_policy(code: str, name: str) -> VariantPolicy:
    """Starts a variant policy in status draft."""
    return VariantPolicy(
        code=code,
        name=name,
        discount=0.0,
        updated_at=0,
        channel="",
        cost=0.0,
        title="",
        active=False,
        pinned=False,
        feature_name="",
        grace_days=0,
        status=VariantPolicyStatus.DRAFT,
    )


class VariantPolicyRule(Protocol):
    """A rule a variant policy must pass. Check returns its problems, or none."""

    def check(self, item: VariantPolicy) -> list[str]: ...


@dataclass
class VariantPolicyRequiredCodeRule:
    message: str

    def check(self, item: VariantPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantPolicyUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: VariantPolicy) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantPolicyGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: VariantPolicy) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class VariantPolicyAllowedNameRule:
    allowed: list[str]

    def check(self, item: VariantPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class VariantPolicyCodePrefixRule:
    prefix: str

    def check(self, item: VariantPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantPolicyValidator:
    """Runs every rule of a variant policy."""

    rules: list[VariantPolicyRule]

    def validate(self, item: VariantPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_policy_validator() -> VariantPolicyValidator:
    return VariantPolicyValidator(
        rules=[VariantPolicyRequiredCodeRule(message="variant policy needs an entry"), VariantPolicyUpdatedAtRangeRule(min=16, max=16), VariantPolicyGraceDaysRangeRule(min=1000, max=86400), VariantPolicyAllowedNameRule(allowed=[]), VariantPolicyCodePrefixRule(prefix="ACM")],
    )


class VariantPolicyStore(Protocol):
    """Keeps variant policies by code."""

    def find(self, code: str) -> VariantPolicy | None: ...

    def save(self, item: VariantPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantPolicy]: ...


@dataclass
class MemoryVariantPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantPolicy]
    order: list[str]

    def find(self, code: str) -> VariantPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantPolicy) -> None:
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

    def list(self) -> list[VariantPolicy]:
        out: list[VariantPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_policy_store() -> VariantPolicyStore:
    return MemoryVariantPolicyStore(items={}, order=[])


@dataclass
class CachedVariantPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantPolicyStore
    entries: dict[str, VariantPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantPolicy]:
        return self.inner.list()


def new_cached_variant_policy_store(inner: MemoryVariantPolicyStore, ttl: int, clock: Clock) -> VariantPolicyStore:
    return CachedVariantPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantPolicyQuery:
    """Selects variant policies. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantPolicy) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantPolicy]) -> list[VariantPolicy]:
        matched: list[VariantPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_policies(store: VariantPolicyStore, query: VariantPolicyQuery) -> list[VariantPolicy]:
    return query.apply(store.list())


class VariantPolicyStep(Protocol):
    """One step of the variant policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantPolicy, value: float) -> float: ...


@dataclass
class VariantPolicyUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: VariantPolicy, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredVariantPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedVariantPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentVariantPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelVariantPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: VariantPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantPolicyEngine:
    """Runs the variant policy steps in order and keeps a trace of each."""

    steps: list[VariantPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: VariantPolicy) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[VariantPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_variant_policy_engine(flags: Registry) -> VariantPolicyEngine:
    return VariantPolicyEngine(
        steps=[VariantPolicyUpdatedAtOffsetAdjuster(weight=1.51), TieredVariantPolicyAdjuster(bounds=[1239.0, 6438.0, 9959.0], rates=[0.91, 0.8, 0.96]), FlaggedVariantPolicyAdjuster(flags=flags, flag="variant-policy-legacy", percent=-5.5), PercentVariantPolicyAdjuster(percent=-10.3), ChannelVariantPolicyAdjuster(factors={"west": 0.84, "east": 0.82, "north": 1.37})],
        trace=[],
        floor=0.3,
        ceiling=41393.4,
    )


@dataclass
class VariantPolicyView:
    """How screens and exports show a variant policy."""

    code: str
    name_text: str
    discount: str
    updated_at: str
    channel: str
    cost: str
    title: str
    active: str
    pinned: str
    feature_name: str
    grace_days_text: str
    status_label: str


def to_variant_policy_view(item: VariantPolicy) -> VariantPolicyView:
    return VariantPolicyView(
        code=truncate(item.code, 40),
        name_text=item.name,
        discount=format(item.discount, ".2f"),
        updated_at=str(item.updated_at),
        channel=item.channel,
        cost=format(item.cost, ".2f"),
        title=item.title,
        active=f"{item.active}",
        pinned=f"{item.pinned}",
        feature_name=item.feature_name,
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_variant_policy_views(items: list[VariantPolicy]) -> list[VariantPolicyView]:
    views: list[VariantPolicyView] = []
    for item in items:
        views.append(to_variant_policy_view(item))
    return views


def sum_variant_policy_view(view: VariantPolicyView) -> float:
    parsed_discount = float(view.discount)
    parsed_updated_at = int(view.updated_at)
    parsed_cost = float(view.cost)
    return parsed_discount + float(parsed_updated_at) + parsed_cost


@dataclass
class VariantPolicyCoordinator:
    """Moves variant policies through their life cycle and keeps a journal of what it did."""

    store: VariantPolicyStore
    validator: VariantPolicyValidator
    clock: Clock
    journal: list[str]
    engine: VariantPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant policy {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_variant_policy_coordinator(
    store: VariantPolicyStore,
    clock: Clock,
    flags: Registry,
) -> VariantPolicyCoordinator:
    return VariantPolicyCoordinator(
        store=store,
        validator=default_variant_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_policy_engine(flags),
    )


def variant_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def variant_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10942.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10942.0:
            break
        spent += amount
        accepted += 1
    return accepted
