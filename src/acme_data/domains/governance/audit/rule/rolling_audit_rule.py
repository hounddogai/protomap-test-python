"""Rolling audit rules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingAuditRuleStatus(StrEnum):
    """Where a rolling audit rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingAuditRule:
    """The record of a rolling audit rule and its current status."""

    code: str
    label: str
    rate: float
    quantity: int
    tags: list[str]
    ends_at: int
    status: RollingAuditRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAuditRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingAuditRuleStatus) -> bool:
        match self.status:
            case RollingAuditRuleStatus.IDLE:
                return next_ == RollingAuditRuleStatus.WARMING
            case RollingAuditRuleStatus.WARMING:
                return next_ == RollingAuditRuleStatus.DRAINING
            case RollingAuditRuleStatus.READY:
                match next_:
                    case RollingAuditRuleStatus.DRAINING | RollingAuditRuleStatus.STOPPED:
                        return True
                return False
            case RollingAuditRuleStatus.DRAINING:
                match next_:
                    case RollingAuditRuleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAuditRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling audit rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.ends_at) - self.rate, 2)

    def copy(self) -> RollingAuditRule:
        return RollingAuditRule(
            code=self.code,
            label=self.label,
            rate=self.rate,
            quantity=self.quantity,
            tags=self.tags,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_audit_rule(code: str, label: str) -> RollingAuditRule:
    """Starts a rolling audit rule in status idle."""
    return RollingAuditRule(
        code=code,
        label=label,
        rate=0.0,
        quantity=0,
        tags=[],
        ends_at=0,
        status=RollingAuditRuleStatus.IDLE,
    )


class RollingAuditRuleRule(Protocol):
    """A rule a rolling audit rule must pass. Check returns its problems, or none."""

    def check(self, item: RollingAuditRule) -> list[str]: ...


@dataclass
class RollingAuditRuleLabelLengthRule:
    max_length: int

    def check(self, item: RollingAuditRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAuditRuleCodePrefixRule:
    prefix: str

    def check(self, item: RollingAuditRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingAuditRuleRequiredLabelRule:
    message: str

    def check(self, item: RollingAuditRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAuditRuleRequiredCodeRule:
    message: str

    def check(self, item: RollingAuditRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAuditRuleCodeLengthRule:
    max_length: int

    def check(self, item: RollingAuditRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAuditRuleValidator:
    """Runs every rule of a rolling audit rule."""

    rules: list[RollingAuditRuleRule]

    def validate(self, item: RollingAuditRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingAuditRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAuditRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_audit_rule_validator() -> RollingAuditRuleValidator:
    return RollingAuditRuleValidator(
        rules=[RollingAuditRuleLabelLengthRule(max_length=1000), RollingAuditRuleCodePrefixRule(prefix="REF"), RollingAuditRuleRequiredLabelRule(message="rolling audit rule needs an entry"), RollingAuditRuleRequiredCodeRule(message="rolling audit rule needs this field"), RollingAuditRuleCodeLengthRule(max_length=86400)],
    )


class RollingAuditRuleStore(Protocol):
    """Keeps rolling audit rules by code."""

    def find(self, code: str) -> RollingAuditRule | None: ...

    def save(self, item: RollingAuditRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAuditRule]: ...


@dataclass
class MemoryRollingAuditRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAuditRule]
    order: list[str]

    def find(self, code: str) -> RollingAuditRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAuditRule) -> None:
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

    def list(self) -> list[RollingAuditRule]:
        out: list[RollingAuditRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_audit_rule_store() -> RollingAuditRuleStore:
    return MemoryRollingAuditRuleStore(items={}, order=[])


@dataclass
class CachedRollingAuditRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAuditRuleStore
    entries: dict[str, RollingAuditRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAuditRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAuditRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAuditRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAuditRule]:
        return self.inner.list()


def new_cached_rolling_audit_rule_store(
    inner: MemoryRollingAuditRuleStore,
    ttl: int,
    clock: Clock,
) -> RollingAuditRuleStore:
    return CachedRollingAuditRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollingAuditRuleQuery:
    """Selects rolling audit rules. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAuditRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAuditRule]) -> list[RollingAuditRule]:
        matched: list[RollingAuditRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_audit_rules(store: RollingAuditRuleStore, query: RollingAuditRuleQuery) -> list[RollingAuditRule]:
    return query.apply(store.list())


class RollingAuditRuleModifier(Protocol):
    """One step of the rolling audit rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingAuditRule, value: float) -> float: ...


@dataclass
class RollingAuditRuleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RollingAuditRule, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class RoundingRollingAuditRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingAuditRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelRollingAuditRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingAuditRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingAuditRuleEngine:
    """Runs the rolling audit rule steps in order and keeps a trace of each."""

    steps: list[RollingAuditRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingAuditRule) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[RollingAuditRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_audit_rule_engine() -> RollingAuditRuleEngine:
    return RollingAuditRuleEngine(
        steps=[RollingAuditRuleEndsAtOffsetAdjuster(weight=0.91), RoundingRollingAuditRuleAdjuster(step=5.0), LabelRollingAuditRuleAdjuster(factors={"south": 1.04})],
        trace=[],
        floor=0.4,
        ceiling=10517.8,
    )


@dataclass
class RollingAuditRuleDesk:
    """Moves rolling audit rules through their life cycle and keeps a journal of what it did."""

    store: RollingAuditRuleStore
    validator: RollingAuditRuleValidator
    clock: Clock
    journal: list[str]
    engine: RollingAuditRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling audit rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingAuditRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling audit rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingAuditRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling audit rule {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_audit_rule_desk(store: RollingAuditRuleStore, clock: Clock) -> RollingAuditRuleDesk:
    return RollingAuditRuleDesk(
        store=store,
        validator=default_rolling_audit_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_audit_rule_engine(),
    )


def rolling_audit_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38617.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38617.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_audit_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
