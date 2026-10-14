"""Default classification rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class DefaultClassificationRuleStatus(StrEnum):
    """Where a default classification rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultClassificationRule:
    """One default classification rule, with what the planners need to act on it."""

    code: str
    name: str
    approved: bool
    unit: str
    active: bool
    version: int
    window_days: int
    capacity: int
    status: DefaultClassificationRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationRuleStatus) -> bool:
        match self.status:
            case DefaultClassificationRuleStatus.OPEN:
                match next_:
                    case DefaultClassificationRuleStatus.IN_REVIEW | DefaultClassificationRuleStatus.ARCHIVED:
                        return True
                return False
            case DefaultClassificationRuleStatus.IN_REVIEW:
                match next_:
                    case DefaultClassificationRuleStatus.REOPENED:
                        return True
                return False
            case DefaultClassificationRuleStatus.RESOLVED:
                match next_:
                    case DefaultClassificationRuleStatus.REOPENED | DefaultClassificationRuleStatus.ARCHIVED:
                        return True
                return False
            case DefaultClassificationRuleStatus.REOPENED:
                match next_:
                    case DefaultClassificationRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultClassificationRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'default classification rule'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.window_days) - float(self.capacity), 2)

    def copy(self) -> DefaultClassificationRule:
        return DefaultClassificationRule(
            code=self.code,
            name=self.name,
            approved=self.approved,
            unit=self.unit,
            active=self.active,
            version=self.version,
            window_days=self.window_days,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_classification_rule(code: str, name: str) -> DefaultClassificationRule:
    """Starts a default classification rule in status open."""
    return DefaultClassificationRule(
        code=code,
        name=name,
        approved=False,
        unit="",
        active=False,
        version=0,
        window_days=0,
        capacity=0,
        status=DefaultClassificationRuleStatus.OPEN,
    )


class DefaultClassificationRuleRule(Protocol):
    """A rule a default classification rule must pass. Check returns its problems, or none."""

    def check(self, item: DefaultClassificationRule) -> list[str]: ...


@dataclass
class DefaultClassificationRuleUnitLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationRule) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationRuleRequiredUnitRule:
    message: str

    def check(self, item: DefaultClassificationRule) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationRuleAllowedUnitRule:
    allowed: list[str]

    def check(self, item: DefaultClassificationRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is inconsistent"]
        return []


@dataclass
class DefaultClassificationRuleValidator:
    """Runs every rule of a default classification rule."""

    rules: list[DefaultClassificationRuleRule]

    def validate(self, item: DefaultClassificationRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultClassificationRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultClassificationRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_classification_rule_validator() -> DefaultClassificationRuleValidator:
    return DefaultClassificationRuleValidator(
        rules=[DefaultClassificationRuleUnitLengthRule(max_length=86400), DefaultClassificationRuleRequiredUnitRule(message="default classification rule needs this field"), DefaultClassificationRuleAllowedUnitRule(allowed=["global"])],
    )


class DefaultClassificationRuleStore(Protocol):
    """Keeps default classification rules by code."""

    def find(self, code: str) -> DefaultClassificationRule | None: ...

    def save(self, item: DefaultClassificationRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultClassificationRule]: ...


@dataclass
class MemoryDefaultClassificationRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultClassificationRule]
    order: list[str]

    def find(self, code: str) -> DefaultClassificationRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultClassificationRule) -> None:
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

    def list(self) -> list[DefaultClassificationRule]:
        out: list[DefaultClassificationRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_classification_rule_store() -> DefaultClassificationRuleStore:
    return MemoryDefaultClassificationRuleStore(items={}, order=[])


@dataclass
class CachedDefaultClassificationRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultClassificationRuleStore
    entries: dict[str, DefaultClassificationRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultClassificationRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultClassificationRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultClassificationRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultClassificationRule]:
        return self.inner.list()


def new_cached_default_classification_rule_store(
    inner: MemoryDefaultClassificationRuleStore,
    ttl: int,
    clock: Clock,
) -> DefaultClassificationRuleStore:
    return CachedDefaultClassificationRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultClassificationRuleQuery:
    """Selects default classification rules. Empty fields match all."""

    unit: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultClassificationRule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultClassificationRule]) -> list[DefaultClassificationRule]:
        matched: list[DefaultClassificationRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_classification_rules(
    store: DefaultClassificationRuleStore,
    query: DefaultClassificationRuleQuery,
) -> list[DefaultClassificationRule]:
    return query.apply(store.list())


@dataclass
class DefaultClassificationRuleView:
    """How screens and exports show a default classification rule."""

    code: str
    name: str
    approved_text: str
    unit: str
    active: str
    version: str
    window_days_text: str
    capacity: str
    status_label: str


def to_default_classification_rule_view(item: DefaultClassificationRule) -> DefaultClassificationRuleView:
    return DefaultClassificationRuleView(
        code=item.code,
        name=item.name,
        approved_text=f"{item.approved}",
        unit=item.unit,
        active=f"{item.active}",
        version=str(item.version),
        window_days_text=str(item.window_days),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_default_classification_rule_views(
    items: list[DefaultClassificationRule],
) -> list[DefaultClassificationRuleView]:
    views: list[DefaultClassificationRuleView] = []
    for item in items:
        views.append(to_default_classification_rule_view(item))
    return views


def sum_default_classification_rule_view(view: DefaultClassificationRuleView) -> float:
    parsed_version = int(view.version)
    parsed_window_days = int(view.window_days_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_version) + float(parsed_window_days) + float(parsed_capacity)


@dataclass
class DefaultClassificationRuleCoordinator:
    """Moves default classification rules through their life cycle and keeps a journal of what it did."""

    store: DefaultClassificationRuleStore
    validator: DefaultClassificationRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultClassificationRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultClassificationRuleStatus.ARCHIVED)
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


def new_default_classification_rule_coordinator(
    store: DefaultClassificationRuleStore,
    clock: Clock,
) -> DefaultClassificationRuleCoordinator:
    return DefaultClassificationRuleCoordinator(
        store=store,
        validator=default_default_classification_rule_validator(),
        clock=clock,
        journal=[],
    )


def default_classification_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def default_classification_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_classification_rule(score: float) -> str:
    """Names the band a default classification rule score falls in."""
    if score < 53.6:
        return "watch"
    if score < 84.1:
        return "medium"
    if score < 95.2:
        return "ok"
    return "critical"
