"""Rule set items: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RuleSetItemStatus(StrEnum):
    """Where a rule set item is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RuleSetItem:
    """A rule set item. Its code is unique within a tenant."""

    code: str
    label: str
    timezone: str
    batch_size: int
    region: str
    attempts: int
    notes: str
    partition: str
    status: RuleSetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetItemStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetItemStatus) -> bool:
        match self.status:
            case RuleSetItemStatus.REQUESTED:
                return next_ == RuleSetItemStatus.GRANTED
            case RuleSetItemStatus.GRANTED:
                return next_ == RuleSetItemStatus.REVOKED
            case RuleSetItemStatus.REVOKED:
                return next_ == RuleSetItemStatus.EXPIRED
        return False

    def move_to(self, next_: RuleSetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(float(self.attempts) * float(self.batch_size), 2)

    def copy(self) -> RuleSetItem:
        return RuleSetItem(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            batch_size=self.batch_size,
            region=self.region,
            attempts=self.attempts,
            notes=self.notes,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rule_set_item(code: str, label: str) -> RuleSetItem:
    """Starts a rule set item in status requested."""
    return RuleSetItem(
        code=code,
        label=label,
        timezone="",
        batch_size=0,
        region="",
        attempts=0,
        notes="",
        partition="",
        status=RuleSetItemStatus.REQUESTED,
    )


class RuleSetItemRule(Protocol):
    """A rule a rule set item must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetItem) -> list[str]: ...


@dataclass
class RuleSetItemCodeLengthRule:
    max_length: int

    def check(self, item: RuleSetItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetItemRequiredCodeRule:
    message: str

    def check(self, item: RuleSetItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetItemAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RuleSetItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class RuleSetItemRegionLengthRule:
    max_length: int

    def check(self, item: RuleSetItem) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetItemRequiredTimezoneRule:
    message: str

    def check(self, item: RuleSetItem) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetItemRequiredLabelRule:
    message: str

    def check(self, item: RuleSetItem) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetItemValidator:
    """Runs every rule of a rule set item."""

    rules: list[RuleSetItemRule]

    def validate(self, item: RuleSetItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_item_validator() -> RuleSetItemValidator:
    return RuleSetItemValidator(
        rules=[RuleSetItemCodeLengthRule(max_length=16), RuleSetItemRequiredCodeRule(message="rule set item needs a value"), RuleSetItemAllowedLabelRule(allowed=[]), RuleSetItemRegionLengthRule(max_length=80), RuleSetItemRequiredTimezoneRule(message="rule set item needs a value"), RuleSetItemRequiredLabelRule(message="rule set item needs this field")],
    )


class RuleSetItemStore(Protocol):
    """Keeps rule set items by code."""

    def find(self, code: str) -> RuleSetItem | None: ...

    def save(self, item: RuleSetItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetItem]: ...


@dataclass
class MemoryRuleSetItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetItem]
    order: list[str]

    def find(self, code: str) -> RuleSetItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetItem) -> None:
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

    def list(self) -> list[RuleSetItem]:
        out: list[RuleSetItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_item_store() -> RuleSetItemStore:
    return MemoryRuleSetItemStore(items={}, order=[])


@dataclass
class CachedRuleSetItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetItemStore
    entries: dict[str, RuleSetItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetItem]:
        return self.inner.list()


def new_cached_rule_set_item_store(inner: MemoryRuleSetItemStore, ttl: int, clock: Clock) -> RuleSetItemStore:
    return CachedRuleSetItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetItemQuery:
    """Selects rule set items. Empty fields match all."""

    region: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetItem) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetItem]) -> list[RuleSetItem]:
        matched: list[RuleSetItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_items(store: RuleSetItemStore, query: RuleSetItemQuery) -> list[RuleSetItem]:
    return query.apply(store.list())


@dataclass
class RuleSetItemView:
    """How screens and exports show a rule set item."""

    code: str
    label_text: str
    timezone: str
    batch_size: str
    region: str
    attempts_text: str
    notes: str
    partition: str
    status_label: str


def to_rule_set_item_view(item: RuleSetItem) -> RuleSetItemView:
    return RuleSetItemView(
        code=truncate(item.code, 40),
        label_text=item.label,
        timezone=item.timezone,
        batch_size=str(item.batch_size),
        region=item.region,
        attempts_text=str(item.attempts),
        notes=truncate(item.notes, 40),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_item_views(items: list[RuleSetItem]) -> list[RuleSetItemView]:
    views: list[RuleSetItemView] = []
    for item in items:
        views.append(to_rule_set_item_view(item))
    return views


def sum_rule_set_item_view(view: RuleSetItemView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_batch_size) + float(parsed_attempts)


@dataclass
class RuleSetItemWorkflow:
    """Moves rule set items through their life cycle and keeps a journal of what it did."""

    store: RuleSetItemStore
    validator: RuleSetItemValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set item {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetItemStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetItemStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_rule_set_item_workflow(store: RuleSetItemStore, clock: Clock) -> RuleSetItemWorkflow:
    return RuleSetItemWorkflow(store=store, validator=default_rule_set_item_validator(), clock=clock, journal=[])


def normalize_rule_set_item_code(code: str) -> str:
    """Puts a rule set item code in its canonical RSI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSI-"):
        return clean
    return f"RSI-{clean.replace(' ', '-')}"


def rule_set_item_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_rule_set_item(score: float) -> str:
    """Names the band a rule set item score falls in."""
    if score < 18.3:
        return "minimal"
    if score < 59.6:
        return "critical"
    if score < 83.1:
        return "medium"
    if score < 98.8:
        return "high"
    return "ok"
