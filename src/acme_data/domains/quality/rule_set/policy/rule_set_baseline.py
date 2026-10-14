"""Rule set baselines: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RuleSetBaselineStatus(StrEnum):
    """Where a rule set baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RuleSetBaseline:
    """A rule set baseline as the rule set team keeps it."""

    code: str
    label: str
    visible: bool
    name: str
    cost: float
    accuracy: float
    status: RuleSetBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RuleSetBaselineStatus) -> bool:
        match self.status:
            case RuleSetBaselineStatus.DRAFT:
                match next_:
                    case RuleSetBaselineStatus.SUSPENDED:
                        return True
                return False
            case RuleSetBaselineStatus.PENDING:
                return next_ == RuleSetBaselineStatus.SUSPENDED or next_ == RuleSetBaselineStatus.CLOSED
            case RuleSetBaselineStatus.ACTIVE:
                return next_ == RuleSetBaselineStatus.SUSPENDED or next_ == RuleSetBaselineStatus.CLOSED
            case RuleSetBaselineStatus.SUSPENDED:
                match next_:
                    case RuleSetBaselineStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(self.cost + self.accuracy, 2)

    def copy(self) -> RuleSetBaseline:
        return RuleSetBaseline(
            code=self.code,
            label=self.label,
            visible=self.visible,
            name=self.name,
            cost=self.cost,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_baseline(code: str, label: str) -> RuleSetBaseline:
    """Starts a rule set baseline in status draft."""
    return RuleSetBaseline(
        code=code,
        label=label,
        visible=False,
        name="",
        cost=0.0,
        accuracy=0.0,
        status=RuleSetBaselineStatus.DRAFT,
    )


class RuleSetBaselineRule(Protocol):
    """A rule a rule set baseline must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetBaseline) -> list[str]: ...


@dataclass
class RuleSetBaselineLabelLengthRule:
    max_length: int

    def check(self, item: RuleSetBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetBaselineCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetBaselineAllowedNameRule:
    allowed: list[str]

    def check(self, item: RuleSetBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class RuleSetBaselineRequiredLabelRule:
    message: str

    def check(self, item: RuleSetBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetBaselineVisibleGuardRule:
    limit: float

    def check(self, item: RuleSetBaseline) -> list[str]:
        if item.visible and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while visible"]
        return []


@dataclass
class RuleSetBaselineValidator:
    """Runs every rule of a rule set baseline."""

    rules: list[RuleSetBaselineRule]

    def validate(self, item: RuleSetBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_baseline_validator() -> RuleSetBaselineValidator:
    return RuleSetBaselineValidator(
        rules=[RuleSetBaselineLabelLengthRule(max_length=16), RuleSetBaselineCodePrefixRule(prefix="ACM"), RuleSetBaselineAllowedNameRule(allowed=["global", "pending", "capped"]), RuleSetBaselineRequiredLabelRule(message="rule set baseline needs this field"), RuleSetBaselineVisibleGuardRule(limit=6.4)],
    )


class RuleSetBaselineStore(Protocol):
    """Keeps rule set baselines by code."""

    def find(self, code: str) -> RuleSetBaseline | None: ...

    def save(self, item: RuleSetBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetBaseline]: ...


@dataclass
class MemoryRuleSetBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetBaseline]
    order: list[str]

    def find(self, code: str) -> RuleSetBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetBaseline) -> None:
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

    def list(self) -> list[RuleSetBaseline]:
        out: list[RuleSetBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_baseline_store() -> RuleSetBaselineStore:
    return MemoryRuleSetBaselineStore(items={}, order=[])


@dataclass
class CachedRuleSetBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetBaselineStore
    entries: dict[str, RuleSetBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetBaseline]:
        return self.inner.list()


def new_cached_rule_set_baseline_store(
    inner: MemoryRuleSetBaselineStore,
    ttl: int,
    clock: Clock,
) -> RuleSetBaselineStore:
    return CachedRuleSetBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetBaselineQuery:
    """Selects rule set baselines. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetBaseline]) -> list[RuleSetBaseline]:
        matched: list[RuleSetBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_baselines(store: RuleSetBaselineStore, query: RuleSetBaselineQuery) -> list[RuleSetBaseline]:
    return query.apply(store.list())


@dataclass
class RuleSetBaselineManager:
    """Moves rule set baselines through their life cycle and keeps a journal of what it did."""

    store: RuleSetBaselineStore
    validator: RuleSetBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_rule_set_baseline_manager(store: RuleSetBaselineStore, clock: Clock) -> RuleSetBaselineManager:
    return RuleSetBaselineManager(
        store=store,
        validator=default_rule_set_baseline_validator(),
        clock=clock,
        journal=[],
    )


def rule_set_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rule_set_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def rule_set_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_rule_set_baseline(score: float) -> str:
    """Names the band a rule set baseline score falls in."""
    if score < 21.3:
        return "critical"
    if score < 31.2:
        return "low"
    if score < 46.7:
        return "ok"
    if score < 70.9:
        return "medium"
    return "watch"
