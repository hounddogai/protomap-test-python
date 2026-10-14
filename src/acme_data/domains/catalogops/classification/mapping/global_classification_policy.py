"""Global classification policies: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalClassificationPolicyStatus(StrEnum):
    """Where a global classification policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalClassificationPolicy:
    """A global classification policy. Its code is unique within a tenant."""

    code: str
    name: str
    owner_id: str
    pinned: bool
    external_ref: str
    ratio: float
    status: GlobalClassificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalClassificationPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalClassificationPolicyStatus) -> bool:
        match self.status:
            case GlobalClassificationPolicyStatus.REQUESTED:
                match next_:
                    case GlobalClassificationPolicyStatus.REVOKED:
                        return True
                return False
            case GlobalClassificationPolicyStatus.GRANTED:
                return next_ == GlobalClassificationPolicyStatus.REVOKED or next_ == GlobalClassificationPolicyStatus.EXPIRED
            case GlobalClassificationPolicyStatus.REVOKED:
                return next_ == GlobalClassificationPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalClassificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global classification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global classification policy'} {self.code}"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> GlobalClassificationPolicy:
        return GlobalClassificationPolicy(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            pinned=self.pinned,
            external_ref=self.external_ref,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_classification_policy(code: str, name: str) -> GlobalClassificationPolicy:
    """Starts a global classification policy in status requested."""
    return GlobalClassificationPolicy(
        code=code,
        name=name,
        owner_id="",
        pinned=False,
        external_ref="",
        ratio=0.0,
        status=GlobalClassificationPolicyStatus.REQUESTED,
    )


class GlobalClassificationPolicyRule(Protocol):
    """A rule a global classification policy must pass. Check returns its problems, or none."""

    def check(self, item: GlobalClassificationPolicy) -> list[str]: ...


@dataclass
class GlobalClassificationPolicyPinnedGuardRule:
    limit: float

    def check(self, item: GlobalClassificationPolicy) -> list[str]:
        if item.pinned and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class GlobalClassificationPolicyRequiredNameRule:
    message: str

    def check(self, item: GlobalClassificationPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalClassificationPolicyRequiredCodeRule:
    message: str

    def check(self, item: GlobalClassificationPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalClassificationPolicyValidator:
    """Runs every rule of a global classification policy."""

    rules: list[GlobalClassificationPolicyRule]

    def validate(self, item: GlobalClassificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalClassificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalClassificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_classification_policy_validator() -> GlobalClassificationPolicyValidator:
    return GlobalClassificationPolicyValidator(
        rules=[GlobalClassificationPolicyPinnedGuardRule(limit=2.8), GlobalClassificationPolicyRequiredNameRule(message="global classification policy needs this field"), GlobalClassificationPolicyRequiredCodeRule(message="global classification policy needs a value")],
    )


class GlobalClassificationPolicyStore(Protocol):
    """Keeps global classification policies by code."""

    def find(self, code: str) -> GlobalClassificationPolicy | None: ...

    def save(self, item: GlobalClassificationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalClassificationPolicy]: ...


@dataclass
class MemoryGlobalClassificationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalClassificationPolicy]
    order: list[str]

    def find(self, code: str) -> GlobalClassificationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalClassificationPolicy) -> None:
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

    def list(self) -> list[GlobalClassificationPolicy]:
        out: list[GlobalClassificationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_classification_policy_store() -> GlobalClassificationPolicyStore:
    return MemoryGlobalClassificationPolicyStore(items={}, order=[])


@dataclass
class CachedGlobalClassificationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalClassificationPolicyStore
    entries: dict[str, GlobalClassificationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalClassificationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalClassificationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalClassificationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalClassificationPolicy]:
        return self.inner.list()


def new_cached_global_classification_policy_store(
    inner: MemoryGlobalClassificationPolicyStore,
    ttl: int,
    clock: Clock,
) -> GlobalClassificationPolicyStore:
    return CachedGlobalClassificationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalClassificationPolicyQuery:
    """Selects global classification policies. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalClassificationPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalClassificationPolicy]) -> list[GlobalClassificationPolicy]:
        matched: list[GlobalClassificationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_classification_policies(
    store: GlobalClassificationPolicyStore,
    query: GlobalClassificationPolicyQuery,
) -> list[GlobalClassificationPolicy]:
    return query.apply(store.list())


class GlobalClassificationPolicyAdjuster(Protocol):
    """One step of the global classification policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalClassificationPolicy, value: float) -> float: ...


@dataclass
class RoundingGlobalClassificationPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalClassificationPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlobalClassificationPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalClassificationPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalClassificationPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalClassificationPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalClassificationPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalClassificationPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameGlobalClassificationPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalClassificationPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalClassificationPolicyRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: GlobalClassificationPolicy, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class GlobalClassificationPolicyEngine:
    """Runs the global classification policy steps in order and keeps a trace of each."""

    steps: list[GlobalClassificationPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalClassificationPolicy) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalClassificationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_classification_policy_engine(flags: Registry) -> GlobalClassificationPolicyEngine:
    return GlobalClassificationPolicyEngine(
        steps=[RoundingGlobalClassificationPolicyAdjuster(step=1.0), TieredGlobalClassificationPolicyAdjuster(bounds=[17.0, 5129.0], rates=[1.09, 0.97]), MinimumGlobalClassificationPolicyAdjuster(minimum=14.9), FlaggedGlobalClassificationPolicyAdjuster(flags=flags, flag="global-classification-policy-weighted", percent=-6.8), NameGlobalClassificationPolicyAdjuster(factors={"east": 1.37, "central": 1.38, "retail": 1.16}), GlobalClassificationPolicyRatioOffsetAdjuster(weight=1.15)],
        trace=[],
        floor=1.0,
        ceiling=36672.2,
    )


@dataclass
class GlobalClassificationPolicyView:
    """How screens and exports show a global classification policy."""

    code: str
    name_text: str
    owner_id: str
    pinned_text: str
    external_ref: str
    ratio: str
    status_label: str


def to_global_classification_policy_view(item: GlobalClassificationPolicy) -> GlobalClassificationPolicyView:
    return GlobalClassificationPolicyView(
        code=truncate(item.code, 120),
        name_text=item.name,
        owner_id=item.owner_id,
        pinned_text=f"{item.pinned}",
        external_ref=item.external_ref,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_classification_policy_views(
    items: list[GlobalClassificationPolicy],
) -> list[GlobalClassificationPolicyView]:
    views: list[GlobalClassificationPolicyView] = []
    for item in items:
        views.append(to_global_classification_policy_view(item))
    return views


def sum_global_classification_policy_view(view: GlobalClassificationPolicyView) -> float:
    parsed_ratio = float(view.ratio)
    return parsed_ratio


@dataclass
class GlobalClassificationPolicyManager:
    """Moves global classification policies through their life cycle and keeps a journal of what it did."""

    store: GlobalClassificationPolicyStore
    validator: GlobalClassificationPolicyValidator
    clock: Clock
    journal: list[str]
    engine: GlobalClassificationPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalClassificationPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalClassificationPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification policy {code} not found")
        result = self.engine.price(item)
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


def new_global_classification_policy_manager(
    store: GlobalClassificationPolicyStore,
    clock: Clock,
    flags: Registry,
) -> GlobalClassificationPolicyManager:
    return GlobalClassificationPolicyManager(
        store=store,
        validator=default_global_classification_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_global_classification_policy_engine(flags),
    )


def global_classification_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_classification_policy(score: float) -> str:
    """Names the band a global classification policy score falls in."""
    if score < 16.6:
        return "minimal"
    if score < 84.4:
        return "ok"
    return "critical"
