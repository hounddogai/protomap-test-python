"""Weighted shadow policies: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.entry.fallback_evaluation_ledger import FallbackEvaluationLedger
from acme_data.domains.mlops.evaluation.entry.scheduled_evaluation_entry import scheduled_evaluation_entry_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WeightedShadowPolicyStatus(StrEnum):
    """Where a weighted shadow policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedShadowPolicy:
    """The record of a weighted shadow policy and its current status."""

    code: str
    name: str
    drift: float
    unit: str
    accuracy: float
    title: str
    threshold: float
    score: float
    locale: str
    status: WeightedShadowPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedShadowPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedShadowPolicyStatus) -> bool:
        match self.status:
            case WeightedShadowPolicyStatus.IDLE:
                return next_ == WeightedShadowPolicyStatus.WARMING
            case WeightedShadowPolicyStatus.WARMING:
                match next_:
                    case WeightedShadowPolicyStatus.READY | WeightedShadowPolicyStatus.STOPPED:
                        return True
                return False
            case WeightedShadowPolicyStatus.READY:
                match next_:
                    case WeightedShadowPolicyStatus.DRAINING:
                        return True
                return False
            case WeightedShadowPolicyStatus.DRAINING:
                return next_ == WeightedShadowPolicyStatus.STOPPED
        return False

    def move_to(self, next_: WeightedShadowPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted shadow policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(self.accuracy + self.threshold, 2)

    def copy(self) -> WeightedShadowPolicy:
        return WeightedShadowPolicy(
            code=self.code,
            name=self.name,
            drift=self.drift,
            unit=self.unit,
            accuracy=self.accuracy,
            title=self.title,
            threshold=self.threshold,
            score=self.score,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_shadow_policy(code: str, name: str) -> WeightedShadowPolicy:
    """Starts a weighted shadow policy in status idle."""
    return WeightedShadowPolicy(
        code=code,
        name=name,
        drift=0.0,
        unit="",
        accuracy=0.0,
        title="",
        threshold=0.0,
        score=0.0,
        locale="",
        status=WeightedShadowPolicyStatus.IDLE,
    )


class WeightedShadowPolicyRule(Protocol):
    """A rule a weighted shadow policy must pass. Check returns its problems, or none."""

    def check(self, item: WeightedShadowPolicy) -> list[str]: ...


@dataclass
class WeightedShadowPolicyRequiredUnitRule:
    message: str

    def check(self, item: WeightedShadowPolicy) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowPolicyScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedShadowPolicy) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedShadowPolicyRequiredNameRule:
    message: str

    def check(self, item: WeightedShadowPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowPolicyThresholdRangeRule:
    min: float
    max: float

    def check(self, item: WeightedShadowPolicy) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class WeightedShadowPolicyValidator:
    """Runs every rule of a weighted shadow policy."""

    rules: list[WeightedShadowPolicyRule]

    def validate(self, item: WeightedShadowPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedShadowPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedShadowPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_shadow_policy_validator() -> WeightedShadowPolicyValidator:
    return WeightedShadowPolicyValidator(
        rules=[WeightedShadowPolicyRequiredUnitRule(message="weighted shadow policy needs this field"), WeightedShadowPolicyScoreRangeRule(min=5.9, max=2753.6), WeightedShadowPolicyRequiredNameRule(message="weighted shadow policy needs this field"), WeightedShadowPolicyThresholdRangeRule(min=0.7, max=3940.5)],
    )


class WeightedShadowPolicyStore(Protocol):
    """Keeps weighted shadow policies by code."""

    def find(self, code: str) -> WeightedShadowPolicy | None: ...

    def save(self, item: WeightedShadowPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedShadowPolicy]: ...


@dataclass
class MemoryWeightedShadowPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedShadowPolicy]
    order: list[str]

    def find(self, code: str) -> WeightedShadowPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedShadowPolicy) -> None:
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

    def list(self) -> list[WeightedShadowPolicy]:
        out: list[WeightedShadowPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_shadow_policy_store() -> WeightedShadowPolicyStore:
    return MemoryWeightedShadowPolicyStore(items={}, order=[])


@dataclass
class CachedWeightedShadowPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedShadowPolicyStore
    entries: dict[str, WeightedShadowPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedShadowPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedShadowPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedShadowPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedShadowPolicy]:
        return self.inner.list()


def new_cached_weighted_shadow_policy_store(
    inner: MemoryWeightedShadowPolicyStore,
    ttl: int,
    clock: Clock,
) -> WeightedShadowPolicyStore:
    return CachedWeightedShadowPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedShadowPolicyQuery:
    """Selects weighted shadow policies. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedShadowPolicy) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedShadowPolicy]) -> list[WeightedShadowPolicy]:
        matched: list[WeightedShadowPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_shadow_policies(
    store: WeightedShadowPolicyStore,
    query: WeightedShadowPolicyQuery,
) -> list[WeightedShadowPolicy]:
    return query.apply(store.list())


@dataclass
class WeightedShadowPolicyManager:
    """Moves weighted shadow policies through their life cycle and keeps a journal of what it did."""

    store: WeightedShadowPolicyStore
    validator: WeightedShadowPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted shadow policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedShadowPolicyStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted shadow policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedShadowPolicyStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_weighted_shadow_policy_manager(
    store: WeightedShadowPolicyStore,
    clock: Clock,
) -> WeightedShadowPolicyManager:
    return WeightedShadowPolicyManager(
        store=store,
        validator=default_weighted_shadow_policy_validator(),
        clock=clock,
        journal=[],
    )


def weighted_shadow_policy_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_weighted_shadow_policy_code(code: str) -> str:
    """Puts a weighted shadow policy code in its canonical WSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSP-"):
        return clean
    return f"WSP-{clean.replace(' ', '-')}"


def weighted_shadow_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78613.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78613.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_evaluation_ledgers_for_policy(items: list[FallbackEvaluationLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_weighted_shadow_policies_from_ledger(
    items: list[FallbackEvaluationLedger],
) -> list[WeightedShadowPolicy]:
    out: list[WeightedShadowPolicy] = []
    for item in items:
        derived = new_weighted_shadow_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_weighted_shadow_policy(item: WeightedShadowPolicy) -> float:
    return scheduled_evaluation_entry_weight(2, True)
