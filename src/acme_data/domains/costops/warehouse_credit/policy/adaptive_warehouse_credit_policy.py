"""Adaptive warehouse credit policies: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.agreement.strict_warehouse_credit_rule import (
    StrictWarehouseCreditRule,
)
from acme_data.domains.costops.warehouse_credit.agreement.warehouse_credit_agreement import (
    classify_warehouse_credit_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveWarehouseCreditPolicyStatus(StrEnum):
    """Where a adaptive warehouse credit policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveWarehouseCreditPolicy:
    """A adaptive warehouse credit policy. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    freshness_hours: int
    retries: int
    column: str
    quantity: int
    status: AdaptiveWarehouseCreditPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveWarehouseCreditPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveWarehouseCreditPolicyStatus) -> bool:
        match self.status:
            case AdaptiveWarehouseCreditPolicyStatus.IDLE:
                return next_ == AdaptiveWarehouseCreditPolicyStatus.WARMING or next_ == AdaptiveWarehouseCreditPolicyStatus.READY
            case AdaptiveWarehouseCreditPolicyStatus.WARMING:
                match next_:
                    case AdaptiveWarehouseCreditPolicyStatus.READY | AdaptiveWarehouseCreditPolicyStatus.STOPPED:
                        return True
                return False
            case AdaptiveWarehouseCreditPolicyStatus.READY:
                match next_:
                    case AdaptiveWarehouseCreditPolicyStatus.DRAINING | AdaptiveWarehouseCreditPolicyStatus.STOPPED:
                        return True
                return False
            case AdaptiveWarehouseCreditPolicyStatus.DRAINING:
                match next_:
                    case AdaptiveWarehouseCreditPolicyStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveWarehouseCreditPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive warehouse credit policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive warehouse credit policy'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.retries) - float(self.quantity), 2)

    def copy(self) -> AdaptiveWarehouseCreditPolicy:
        return AdaptiveWarehouseCreditPolicy(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            column=self.column,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_warehouse_credit_policy(code: str, name: str) -> AdaptiveWarehouseCreditPolicy:
    """Starts a adaptive warehouse credit policy in status idle."""
    return AdaptiveWarehouseCreditPolicy(
        code=code,
        name=name,
        model_id="",
        freshness_hours=0,
        retries=0,
        column="",
        quantity=0,
        status=AdaptiveWarehouseCreditPolicyStatus.IDLE,
    )


class AdaptiveWarehouseCreditPolicyRule(Protocol):
    """A rule a adaptive warehouse credit policy must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveWarehouseCreditPolicy) -> list[str]: ...


@dataclass
class AdaptiveWarehouseCreditPolicyCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveWarehouseCreditPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveWarehouseCreditPolicyRequiredNameRule:
    message: str

    def check(self, item: AdaptiveWarehouseCreditPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveWarehouseCreditPolicyRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveWarehouseCreditPolicy) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveWarehouseCreditPolicyAllowedColumnRule:
    allowed: list[str]

    def check(self, item: AdaptiveWarehouseCreditPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is stale"]
        return []


@dataclass
class AdaptiveWarehouseCreditPolicyValidator:
    """Runs every rule of a adaptive warehouse credit policy."""

    rules: list[AdaptiveWarehouseCreditPolicyRule]

    def validate(self, item: AdaptiveWarehouseCreditPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveWarehouseCreditPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveWarehouseCreditPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_warehouse_credit_policy_validator() -> AdaptiveWarehouseCreditPolicyValidator:
    return AdaptiveWarehouseCreditPolicyValidator(
        rules=[AdaptiveWarehouseCreditPolicyCodePrefixRule(prefix="OPS"), AdaptiveWarehouseCreditPolicyRequiredNameRule(message="adaptive warehouse credit policy needs this field"), AdaptiveWarehouseCreditPolicyRetriesRangeRule(min=32, max=255), AdaptiveWarehouseCreditPolicyAllowedColumnRule(allowed=["capped", "capped"])],
    )


class AdaptiveWarehouseCreditPolicyStore(Protocol):
    """Keeps adaptive warehouse credit policies by code."""

    def find(self, code: str) -> AdaptiveWarehouseCreditPolicy | None: ...

    def save(self, item: AdaptiveWarehouseCreditPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveWarehouseCreditPolicy]: ...


@dataclass
class MemoryAdaptiveWarehouseCreditPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveWarehouseCreditPolicy]
    order: list[str]

    def find(self, code: str) -> AdaptiveWarehouseCreditPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveWarehouseCreditPolicy) -> None:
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

    def list(self) -> list[AdaptiveWarehouseCreditPolicy]:
        out: list[AdaptiveWarehouseCreditPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_warehouse_credit_policy_store() -> AdaptiveWarehouseCreditPolicyStore:
    return MemoryAdaptiveWarehouseCreditPolicyStore(items={}, order=[])


@dataclass
class CachedAdaptiveWarehouseCreditPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveWarehouseCreditPolicyStore
    entries: dict[str, AdaptiveWarehouseCreditPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveWarehouseCreditPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveWarehouseCreditPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveWarehouseCreditPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveWarehouseCreditPolicy]:
        return self.inner.list()


def new_cached_adaptive_warehouse_credit_policy_store(
    inner: MemoryAdaptiveWarehouseCreditPolicyStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveWarehouseCreditPolicyStore:
    return CachedAdaptiveWarehouseCreditPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveWarehouseCreditPolicyQuery:
    """Selects adaptive warehouse credit policies. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveWarehouseCreditPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveWarehouseCreditPolicy]) -> list[AdaptiveWarehouseCreditPolicy]:
        matched: list[AdaptiveWarehouseCreditPolicy] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_warehouse_credit_policies(
    store: AdaptiveWarehouseCreditPolicyStore,
    query: AdaptiveWarehouseCreditPolicyQuery,
) -> list[AdaptiveWarehouseCreditPolicy]:
    return query.apply(store.list())


@dataclass
class AdaptiveWarehouseCreditPolicyView:
    """How screens and exports show a adaptive warehouse credit policy."""

    code_text: str
    name: str
    model_id: str
    freshness_hours: str
    retries_text: str
    column: str
    quantity: str
    status_label: str


def to_adaptive_warehouse_credit_policy_view(
    item: AdaptiveWarehouseCreditPolicy,
) -> AdaptiveWarehouseCreditPolicyView:
    return AdaptiveWarehouseCreditPolicyView(
        code_text=truncate(item.code, 64),
        name=truncate(item.name, 64),
        model_id=truncate(item.model_id, 120),
        freshness_hours=str(item.freshness_hours),
        retries_text=str(item.retries),
        column=item.column,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_warehouse_credit_policy_views(
    items: list[AdaptiveWarehouseCreditPolicy],
) -> list[AdaptiveWarehouseCreditPolicyView]:
    views: list[AdaptiveWarehouseCreditPolicyView] = []
    for item in items:
        views.append(to_adaptive_warehouse_credit_policy_view(item))
    return views


def sum_adaptive_warehouse_credit_policy_view(view: AdaptiveWarehouseCreditPolicyView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_retries = int(view.retries_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_freshness_hours) + float(parsed_retries) + float(parsed_quantity)


@dataclass
class AdaptiveWarehouseCreditPolicyWorkflow:
    """Moves adaptive warehouse credit policies through their life cycle and keeps a journal of what it did."""

    store: AdaptiveWarehouseCreditPolicyStore
    validator: AdaptiveWarehouseCreditPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive warehouse credit policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveWarehouseCreditPolicyStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive warehouse credit policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveWarehouseCreditPolicyStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_adaptive_warehouse_credit_policy_workflow(
    store: AdaptiveWarehouseCreditPolicyStore,
    clock: Clock,
) -> AdaptiveWarehouseCreditPolicyWorkflow:
    return AdaptiveWarehouseCreditPolicyWorkflow(
        store=store,
        validator=default_adaptive_warehouse_credit_policy_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_warehouse_credit_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_warehouse_credit_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_adaptive_warehouse_credit_policy(score: float) -> str:
    """Names the band a adaptive warehouse credit policy score falls in."""
    if score < 3.9:
        return "watch"
    if score < 57.0:
        return "high"
    if score < 88.2:
        return "critical"
    return "ok"


def summarize_strict_warehouse_credit_rules_for_policy(items: list[StrictWarehouseCreditRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_adaptive_warehouse_credit_policies_from_rule(
    items: list[StrictWarehouseCreditRule],
) -> list[AdaptiveWarehouseCreditPolicy]:
    out: list[AdaptiveWarehouseCreditPolicy] = []
    for item in items:
        derived = new_adaptive_warehouse_credit_policy(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_adaptive_warehouse_credit_policy(item: AdaptiveWarehouseCreditPolicy) -> str:
    return classify_warehouse_credit_agreement(item.weighted_exposure())
