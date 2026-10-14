"""Tag policy targets: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.policy_budget.strict_tag_policy_metric import StrictTagPolicyMetric
from acme_data.domains.catalogops.tag_policy.policy_budget.weighted_tag_policy_budget import (
    classify_weighted_tag_policy_budget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TagPolicyTargetStatus(StrEnum):
    """Where a tag policy target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TagPolicyTarget:
    """The record of a tag policy target and its current status."""

    code: str
    name: str
    ceiling: float
    retries: int
    phone: str
    floor_value: float
    status: TagPolicyTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyTargetStatus) -> bool:
        match self.status:
            case TagPolicyTargetStatus.CREATED:
                match next_:
                    case TagPolicyTargetStatus.VALIDATED:
                        return True
                return False
            case TagPolicyTargetStatus.VALIDATED:
                match next_:
                    case TagPolicyTargetStatus.PUBLISHED | TagPolicyTargetStatus.RETIRED:
                        return True
                return False
            case TagPolicyTargetStatus.PUBLISHED:
                match next_:
                    case TagPolicyTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tag policy target'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.ceiling - float(self.retries), 2)

    def copy(self) -> TagPolicyTarget:
        return TagPolicyTarget(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            retries=self.retries,
            phone=self.phone,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tag_policy_target(code: str, name: str) -> TagPolicyTarget:
    """Starts a tag policy target in status created."""
    return TagPolicyTarget(
        code=code,
        name=name,
        ceiling=0.0,
        retries=0,
        phone="",
        floor_value=0.0,
        status=TagPolicyTargetStatus.CREATED,
    )


class TagPolicyTargetRule(Protocol):
    """A rule a tag policy target must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyTarget) -> list[str]: ...


@dataclass
class TagPolicyTargetRetriesRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyTarget) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class TagPolicyTargetCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyTargetValidator:
    """Runs every rule of a tag policy target."""

    rules: list[TagPolicyTargetRule]

    def validate(self, item: TagPolicyTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_target_validator() -> TagPolicyTargetValidator:
    return TagPolicyTargetValidator(
        rules=[TagPolicyTargetRetriesRangeRule(min=64, max=80), TagPolicyTargetAllowedCodeRule(allowed=["batched", "tiered", "weighted"]), TagPolicyTargetCodePrefixRule(prefix="ACM")],
    )


class TagPolicyTargetStore(Protocol):
    """Keeps tag policy targets by code."""

    def find(self, code: str) -> TagPolicyTarget | None: ...

    def save(self, item: TagPolicyTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyTarget]: ...


@dataclass
class MemoryTagPolicyTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyTarget]
    order: list[str]

    def find(self, code: str) -> TagPolicyTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyTarget) -> None:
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

    def list(self) -> list[TagPolicyTarget]:
        out: list[TagPolicyTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_target_store() -> TagPolicyTargetStore:
    return MemoryTagPolicyTargetStore(items={}, order=[])


@dataclass
class CachedTagPolicyTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyTargetStore
    entries: dict[str, TagPolicyTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyTarget]:
        return self.inner.list()


def new_cached_tag_policy_target_store(
    inner: MemoryTagPolicyTargetStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyTargetStore:
    return CachedTagPolicyTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyTargetQuery:
    """Selects tag policy targets. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyTarget]) -> list[TagPolicyTarget]:
        matched: list[TagPolicyTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_targets(store: TagPolicyTargetStore, query: TagPolicyTargetQuery) -> list[TagPolicyTarget]:
    return query.apply(store.list())


@dataclass
class TagPolicyTargetWorkflow:
    """Moves tag policy targets through their life cycle and keeps a journal of what it did."""

    store: TagPolicyTargetStore
    validator: TagPolicyTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy target {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyTargetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyTargetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_tag_policy_target_workflow(store: TagPolicyTargetStore, clock: Clock) -> TagPolicyTargetWorkflow:
    return TagPolicyTargetWorkflow(
        store=store,
        validator=default_tag_policy_target_validator(),
        clock=clock,
        journal=[],
    )


def tag_policy_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54301.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54301.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tag_policy_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tag_policy_target(score: float) -> str:
    """Names the band a tag policy target score falls in."""
    if score < 33.0:
        return "watch"
    if score < 58.3:
        return "ok"
    if score < 69.2:
        return "minimal"
    return "elevated"


def summarize_strict_tag_policy_metrics_for_target(items: list[StrictTagPolicyMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_tag_policy_targets_from_metric(items: list[StrictTagPolicyMetric]) -> list[TagPolicyTarget]:
    out: list[TagPolicyTarget] = []
    for item in items:
        derived = new_tag_policy_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_tag_policy_target(item: TagPolicyTarget) -> str:
    return classify_weighted_tag_policy_budget(item.adjusted_value())
