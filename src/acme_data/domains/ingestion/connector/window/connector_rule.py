"""Connector rules: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConnectorRuleStatus(StrEnum):
    """Where a connector rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConnectorRule:
    """The record of a connector rule and its current status."""

    code: str
    label: str
    external_ref: str
    model_id: str
    unit: str
    revision: int
    visible: bool
    weight: float
    channel: str
    quantity: int
    grace_days: int
    status: ConnectorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConnectorRuleStatus) -> bool:
        match self.status:
            case ConnectorRuleStatus.OPEN:
                return next_ == ConnectorRuleStatus.REOPENED
            case ConnectorRuleStatus.IN_REVIEW:
                return next_ == ConnectorRuleStatus.REOPENED or next_ == ConnectorRuleStatus.ARCHIVED
            case ConnectorRuleStatus.RESOLVED:
                match next_:
                    case ConnectorRuleStatus.REOPENED:
                        return True
                return False
            case ConnectorRuleStatus.REOPENED:
                match next_:
                    case ConnectorRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.revision) * float(self.grace_days), 2)

    def copy(self) -> ConnectorRule:
        return ConnectorRule(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            model_id=self.model_id,
            unit=self.unit,
            revision=self.revision,
            visible=self.visible,
            weight=self.weight,
            channel=self.channel,
            quantity=self.quantity,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_connector_rule(code: str, label: str) -> ConnectorRule:
    """Starts a connector rule in status open."""
    return ConnectorRule(
        code=code,
        label=label,
        external_ref="",
        model_id="",
        unit="",
        revision=0,
        visible=False,
        weight=0.0,
        channel="",
        quantity=0,
        grace_days=0,
        status=ConnectorRuleStatus.OPEN,
    )


class ConnectorRuleRule(Protocol):
    """A rule a connector rule must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorRule) -> list[str]: ...


@dataclass
class ConnectorRuleLabelLengthRule:
    max_length: int

    def check(self, item: ConnectorRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorRuleExternalRefLengthRule:
    max_length: int

    def check(self, item: ConnectorRule) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorRuleCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorRuleValidator:
    """Runs every rule of a connector rule."""

    rules: list[ConnectorRuleRule]

    def validate(self, item: ConnectorRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_rule_validator() -> ConnectorRuleValidator:
    return ConnectorRuleValidator(
        rules=[ConnectorRuleLabelLengthRule(max_length=32), ConnectorRuleExternalRefLengthRule(max_length=3600), ConnectorRuleCodePrefixRule(prefix="REF")],
    )


class ConnectorRuleStore(Protocol):
    """Keeps connector rules by code."""

    def find(self, code: str) -> ConnectorRule | None: ...

    def save(self, item: ConnectorRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorRule]: ...


@dataclass
class MemoryConnectorRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorRule]
    order: list[str]

    def find(self, code: str) -> ConnectorRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorRule) -> None:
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

    def list(self) -> list[ConnectorRule]:
        out: list[ConnectorRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_rule_store() -> ConnectorRuleStore:
    return MemoryConnectorRuleStore(items={}, order=[])


@dataclass
class CachedConnectorRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorRuleStore
    entries: dict[str, ConnectorRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorRule]:
        return self.inner.list()


def new_cached_connector_rule_store(inner: MemoryConnectorRuleStore, ttl: int, clock: Clock) -> ConnectorRuleStore:
    return CachedConnectorRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorRuleQuery:
    """Selects connector rules. Empty fields match all."""

    unit: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorRule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorRule]) -> list[ConnectorRule]:
        matched: list[ConnectorRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_rules(store: ConnectorRuleStore, query: ConnectorRuleQuery) -> list[ConnectorRule]:
    return query.apply(store.list())


class ConnectorRuleModifier(Protocol):
    """One step of the connector rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorRule, value: float) -> float: ...


@dataclass
class FlaggedConnectorRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentConnectorRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapConnectorRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingConnectorRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitConnectorRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ConnectorRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConnectorRuleEngine:
    """Runs the connector rule steps in order and keeps a trace of each."""

    steps: list[ConnectorRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorRule) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_rule_engine(flags: Registry) -> ConnectorRuleEngine:
    return ConnectorRuleEngine(
        steps=[FlaggedConnectorRuleAdjuster(flags=flags, flag="connector-rule-rolling", percent=2.7), PercentConnectorRuleAdjuster(percent=13.6), CapConnectorRuleAdjuster(cap=27161.0), RoundingConnectorRuleAdjuster(step=5.0), UnitConnectorRuleAdjuster(factors={"south": 0.74})],
        trace=[],
        floor=0.0,
        ceiling=45955.6,
    )


def connector_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_connector_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
