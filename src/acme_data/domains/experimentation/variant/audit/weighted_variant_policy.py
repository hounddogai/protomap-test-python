"""Weighted variant policies: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedVariantPolicyStatus(StrEnum):
    """Where a weighted variant policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedVariantPolicy:
    """A weighted variant policy. Its code is unique within a tenant."""

    code: str
    title: str
    grace_days: int
    description: str
    null_ratio: float
    name: str
    owner_team: str
    duration_minutes: int
    status: WeightedVariantPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedVariantPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedVariantPolicyStatus) -> bool:
        match self.status:
            case WeightedVariantPolicyStatus.OPEN:
                return next_ == WeightedVariantPolicyStatus.REOPENED
            case WeightedVariantPolicyStatus.IN_REVIEW:
                match next_:
                    case WeightedVariantPolicyStatus.RESOLVED:
                        return True
                return False
            case WeightedVariantPolicyStatus.RESOLVED:
                return next_ == WeightedVariantPolicyStatus.ARCHIVED
            case WeightedVariantPolicyStatus.REOPENED:
                match next_:
                    case WeightedVariantPolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedVariantPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted variant policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted variant policy'} {self.code}"

    def net_load(self) -> float:
        return round(self.null_ratio - float(self.grace_days), 2)

    def copy(self) -> WeightedVariantPolicy:
        return WeightedVariantPolicy(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            description=self.description,
            null_ratio=self.null_ratio,
            name=self.name,
            owner_team=self.owner_team,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_variant_policy(code: str, title: str) -> WeightedVariantPolicy:
    """Starts a weighted variant policy in status open."""
    return WeightedVariantPolicy(
        code=code,
        title=title,
        grace_days=0,
        description="",
        null_ratio=0.0,
        name="",
        owner_team="",
        duration_minutes=0,
        status=WeightedVariantPolicyStatus.OPEN,
    )


class WeightedVariantPolicyRule(Protocol):
    """A rule a weighted variant policy must pass. Check returns its problems, or none."""

    def check(self, item: WeightedVariantPolicy) -> list[str]: ...


@dataclass
class WeightedVariantPolicyRequiredTitleRule:
    message: str

    def check(self, item: WeightedVariantPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantPolicyAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedVariantPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class WeightedVariantPolicyDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedVariantPolicy) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class WeightedVariantPolicyRequiredCodeRule:
    message: str

    def check(self, item: WeightedVariantPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantPolicyCodePrefixRule:
    prefix: str

    def check(self, item: WeightedVariantPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedVariantPolicyValidator:
    """Runs every rule of a weighted variant policy."""

    rules: list[WeightedVariantPolicyRule]

    def validate(self, item: WeightedVariantPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedVariantPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedVariantPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_variant_policy_validator() -> WeightedVariantPolicyValidator:
    return WeightedVariantPolicyValidator(
        rules=[WeightedVariantPolicyRequiredTitleRule(message="weighted variant policy needs a value"), WeightedVariantPolicyAllowedTitleRule(allowed=[]), WeightedVariantPolicyDurationMinutesRangeRule(min=32, max=255), WeightedVariantPolicyRequiredCodeRule(message="weighted variant policy needs a value"), WeightedVariantPolicyCodePrefixRule(prefix="OPS")],
    )


class WeightedVariantPolicyStore(Protocol):
    """Keeps weighted variant policies by code."""

    def find(self, code: str) -> WeightedVariantPolicy | None: ...

    def save(self, item: WeightedVariantPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedVariantPolicy]: ...


@dataclass
class MemoryWeightedVariantPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedVariantPolicy]
    order: list[str]

    def find(self, code: str) -> WeightedVariantPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedVariantPolicy) -> None:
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

    def list(self) -> list[WeightedVariantPolicy]:
        out: list[WeightedVariantPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_variant_policy_store() -> WeightedVariantPolicyStore:
    return MemoryWeightedVariantPolicyStore(items={}, order=[])


@dataclass
class CachedWeightedVariantPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedVariantPolicyStore
    entries: dict[str, WeightedVariantPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedVariantPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedVariantPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedVariantPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedVariantPolicy]:
        return self.inner.list()


def new_cached_weighted_variant_policy_store(
    inner: MemoryWeightedVariantPolicyStore,
    ttl: int,
    clock: Clock,
) -> WeightedVariantPolicyStore:
    return CachedWeightedVariantPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedVariantPolicyQuery:
    """Selects weighted variant policies. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedVariantPolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedVariantPolicy]) -> list[WeightedVariantPolicy]:
        matched: list[WeightedVariantPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_variant_policies(
    store: WeightedVariantPolicyStore,
    query: WeightedVariantPolicyQuery,
) -> list[WeightedVariantPolicy]:
    return query.apply(store.list())


@dataclass
class WeightedVariantPolicyReport:
    """Totals of weighted variant policies by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_weighted_variant_policy_report(
    title: str,
    items: list[WeightedVariantPolicy],
    clock: Clock,
) -> WeightedVariantPolicyReport:
    groups: dict[str, list[WeightedVariantPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedVariantPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return WeightedVariantPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedVariantPolicyManager:
    """Moves weighted variant policies through their life cycle and keeps a journal of what it did."""

    store: WeightedVariantPolicyStore
    validator: WeightedVariantPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedVariantPolicyStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted variant policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedVariantPolicyStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_weighted_variant_policy_manager(
    store: WeightedVariantPolicyStore,
    clock: Clock,
) -> WeightedVariantPolicyManager:
    return WeightedVariantPolicyManager(
        store=store,
        validator=default_weighted_variant_policy_validator(),
        clock=clock,
        journal=[],
    )


def weighted_variant_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_variant_policy(score: float) -> str:
    """Names the band a weighted variant policy score falls in."""
    if score < 41.4:
        return "high"
    if score < 72.2:
        return "ok"
    return "critical"


def weighted_variant_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91947.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91947.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_variant_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
