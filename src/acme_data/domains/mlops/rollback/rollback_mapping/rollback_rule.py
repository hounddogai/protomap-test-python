"""Rollback rules: the record, its validation rules, stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_quota.default_feature_view_quota import DefaultFeatureViewQuota
from acme_data.domains.mlops.feature_view.view_quota.feature_view_reservation import (
    normalize_feature_view_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class RollbackRuleStatus(StrEnum):
    """Where a rollback rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollbackRule:
    """A rollback rule. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    name: str
    attributes: dict[str, str]
    accuracy: float
    duration_minutes: int
    schema_version: int
    status: RollbackRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollbackRuleStatus) -> bool:
        match self.status:
            case RollbackRuleStatus.IDLE:
                match next_:
                    case RollbackRuleStatus.WARMING:
                        return True
                return False
            case RollbackRuleStatus.WARMING:
                return next_ == RollbackRuleStatus.DRAINING or next_ == RollbackRuleStatus.STOPPED
            case RollbackRuleStatus.READY:
                match next_:
                    case RollbackRuleStatus.DRAINING:
                        return True
                return False
            case RollbackRuleStatus.DRAINING:
                match next_:
                    case RollbackRuleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.accuracy + float(self.schema_version), 2)

    def copy(self) -> RollbackRule:
        return RollbackRule(
            code=self.code,
            label=self.label,
            visible=self.visible,
            name=self.name,
            attributes=self.attributes,
            accuracy=self.accuracy,
            duration_minutes=self.duration_minutes,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_rule(code: str, label: str) -> RollbackRule:
    """Starts a rollback rule in status idle."""
    return RollbackRule(
        code=code,
        label=label,
        visible=False,
        name="",
        attributes={},
        accuracy=0.0,
        duration_minutes=0,
        schema_version=0,
        status=RollbackRuleStatus.IDLE,
    )


class RollbackRuleRule(Protocol):
    """A rule a rollback rule must pass. Check returns its problems, or none."""

    def check(self, item: RollbackRule) -> list[str]: ...


@dataclass
class RollbackRuleNameLengthRule:
    max_length: int

    def check(self, item: RollbackRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackRuleCodePrefixRule:
    prefix: str

    def check(self, item: RollbackRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackRuleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollbackRule) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class RollbackRuleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RollbackRule) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class RollbackRuleValidator:
    """Runs every rule of a rollback rule."""

    rules: list[RollbackRuleRule]

    def validate(self, item: RollbackRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_rule_validator() -> RollbackRuleValidator:
    return RollbackRuleValidator(
        rules=[RollbackRuleNameLengthRule(max_length=32), RollbackRuleCodePrefixRule(prefix="X"), RollbackRuleSchemaVersionRangeRule(min=64, max=1000), RollbackRuleDurationMinutesRangeRule(min=16, max=120)],
    )


class RollbackRuleStore(Protocol):
    """Keeps rollback rules by code."""

    def find(self, code: str) -> RollbackRule | None: ...

    def save(self, item: RollbackRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackRule]: ...


@dataclass
class MemoryRollbackRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackRule]
    order: list[str]

    def find(self, code: str) -> RollbackRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackRule) -> None:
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

    def list(self) -> list[RollbackRule]:
        out: list[RollbackRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_rule_store() -> RollbackRuleStore:
    return MemoryRollbackRuleStore(items={}, order=[])


@dataclass
class CachedRollbackRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackRuleStore
    entries: dict[str, RollbackRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackRule]:
        return self.inner.list()


def new_cached_rollback_rule_store(inner: MemoryRollbackRuleStore, ttl: int, clock: Clock) -> RollbackRuleStore:
    return CachedRollbackRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackRuleQuery:
    """Selects rollback rules. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackRule]) -> list[RollbackRule]:
        matched: list[RollbackRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_rules(store: RollbackRuleStore, query: RollbackRuleQuery) -> list[RollbackRule]:
    return query.apply(store.list())


def merge_rollback_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15650.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15650.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_feature_view_quotas_for_rule(items: list[DefaultFeatureViewQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_rollback_rules_from_quota(items: list[DefaultFeatureViewQuota]) -> list[RollbackRule]:
    out: list[RollbackRule] = []
    for item in items:
        derived = new_rollback_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_rollback_rule(item: RollbackRule) -> str:
    return normalize_feature_view_reservation_code(item.code)
