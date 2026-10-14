"""Rule set policies: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.override_item.global_expectation_override import (
    GlobalExpectationOverride,
)
from acme_data.domains.quality.expectation.override_item.pending_expectation_override import (
    pending_expectation_override_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetPolicyStatus(StrEnum):
    """Where a rule set policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RuleSetPolicy:
    """The record of a rule set policy and its current status."""

    code: str
    name: str
    maximum: float
    revision: int
    updated_at: int
    status: RuleSetPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RuleSetPolicyStatus) -> bool:
        match self.status:
            case RuleSetPolicyStatus.DRAFT:
                match next_:
                    case RuleSetPolicyStatus.SUSPENDED | RuleSetPolicyStatus.CLOSED:
                        return True
                return False
            case RuleSetPolicyStatus.PENDING:
                return next_ == RuleSetPolicyStatus.ACTIVE or next_ == RuleSetPolicyStatus.CLOSED
            case RuleSetPolicyStatus.ACTIVE:
                return next_ == RuleSetPolicyStatus.CLOSED
            case RuleSetPolicyStatus.SUSPENDED:
                return next_ == RuleSetPolicyStatus.CLOSED
        return False

    def move_to(self, next_: RuleSetPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'rule set policy'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.updated_at) - self.maximum, 2)

    def copy(self) -> RuleSetPolicy:
        return RuleSetPolicy(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            revision=self.revision,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_policy(code: str, name: str) -> RuleSetPolicy:
    """Starts a rule set policy in status draft."""
    return RuleSetPolicy(
        code=code,
        name=name,
        maximum=0.0,
        revision=0,
        updated_at=0,
        status=RuleSetPolicyStatus.DRAFT,
    )


class RuleSetPolicyRule(Protocol):
    """A rule a rule set policy must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetPolicy) -> list[str]: ...


@dataclass
class RuleSetPolicyCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetPolicyRequiredCodeRule:
    message: str

    def check(self, item: RuleSetPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetPolicyMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetPolicy) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetPolicyRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetPolicy) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetPolicyRequiredNameRule:
    message: str

    def check(self, item: RuleSetPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetPolicyUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetPolicy) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetPolicyValidator:
    """Runs every rule of a rule set policy."""

    rules: list[RuleSetPolicyRule]

    def validate(self, item: RuleSetPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_policy_validator() -> RuleSetPolicyValidator:
    return RuleSetPolicyValidator(
        rules=[RuleSetPolicyCodePrefixRule(prefix="ACM"), RuleSetPolicyRequiredCodeRule(message="rule set policy needs this field"), RuleSetPolicyMaximumRangeRule(min=6.6, max=4208.4), RuleSetPolicyRevisionRangeRule(min=80, max=1000), RuleSetPolicyRequiredNameRule(message="rule set policy needs this field"), RuleSetPolicyUpdatedAtRangeRule(min=3600, max=3600)],
    )


class RuleSetPolicyStore(Protocol):
    """Keeps rule set policies by code."""

    def find(self, code: str) -> RuleSetPolicy | None: ...

    def save(self, item: RuleSetPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetPolicy]: ...


@dataclass
class MemoryRuleSetPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetPolicy]
    order: list[str]

    def find(self, code: str) -> RuleSetPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetPolicy) -> None:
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

    def list(self) -> list[RuleSetPolicy]:
        out: list[RuleSetPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_policy_store() -> RuleSetPolicyStore:
    return MemoryRuleSetPolicyStore(items={}, order=[])


@dataclass
class CachedRuleSetPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetPolicyStore
    entries: dict[str, RuleSetPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetPolicy]:
        return self.inner.list()


def new_cached_rule_set_policy_store(inner: MemoryRuleSetPolicyStore, ttl: int, clock: Clock) -> RuleSetPolicyStore:
    return CachedRuleSetPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetPolicyQuery:
    """Selects rule set policies. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetPolicy]) -> list[RuleSetPolicy]:
        matched: list[RuleSetPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_policies(store: RuleSetPolicyStore, query: RuleSetPolicyQuery) -> list[RuleSetPolicy]:
    return query.apply(store.list())


@dataclass
class RuleSetPolicyReport:
    """Totals of rule set policies by name."""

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


def build_rule_set_policy_report(title: str, items: list[RuleSetPolicy], clock: Clock) -> RuleSetPolicyReport:
    groups: dict[str, list[RuleSetPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return RuleSetPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rule_set_policy(score: float) -> str:
    """Names the band a rule set policy score falls in."""
    if score < 29.1:
        return "watch"
    if score < 48.3:
        return "minimal"
    if score < 69.5:
        return "critical"
    if score < 89.4:
        return "ok"
    return "high"


def rule_set_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42178.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42178.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rule_set_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_expectation_overrides_for_policy(items: list[GlobalExpectationOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_rule_set_policies_from_override(items: list[GlobalExpectationOverride]) -> list[RuleSetPolicy]:
    out: list[RuleSetPolicy] = []
    for item in items:
        derived = new_rule_set_policy(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_rule_set_policy(item: RuleSetPolicy) -> str:
    return pending_expectation_override_bucket(item.net_load())
