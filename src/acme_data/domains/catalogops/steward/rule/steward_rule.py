"""Steward rules: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StewardRuleStatus(StrEnum):
    """Where a steward rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StewardRule:
    """A steward rule as the steward team keeps it."""

    code: str
    label: str
    column: str
    title: str
    discount: float
    status: StewardRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StewardRuleStatus) -> bool:
        match self.status:
            case StewardRuleStatus.PROPOSED:
                match next_:
                    case StewardRuleStatus.WITHDRAWN:
                        return True
                return False
            case StewardRuleStatus.APPROVED:
                return next_ == StewardRuleStatus.WITHDRAWN
            case StewardRuleStatus.REJECTED:
                return next_ == StewardRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: StewardRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> StewardRule:
        return StewardRule(
            code=self.code,
            label=self.label,
            column=self.column,
            title=self.title,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_steward_rule(code: str, label: str) -> StewardRule:
    """Starts a steward rule in status proposed."""
    return StewardRule(code=code, label=label, column="", title="", discount=0.0, status=StewardRuleStatus.PROPOSED)


class StewardRuleRule(Protocol):
    """A rule a steward rule must pass. Check returns its problems, or none."""

    def check(self, item: StewardRule) -> list[str]: ...


@dataclass
class StewardRuleRequiredLabelRule:
    message: str

    def check(self, item: StewardRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardRuleRequiredCodeRule:
    message: str

    def check(self, item: StewardRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardRuleColumnLengthRule:
    max_length: int

    def check(self, item: StewardRule) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardRuleCodeLengthRule:
    max_length: int

    def check(self, item: StewardRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardRuleRequiredTitleRule:
    message: str

    def check(self, item: StewardRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardRuleValidator:
    """Runs every rule of a steward rule."""

    rules: list[StewardRuleRule]

    def validate(self, item: StewardRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_rule_validator() -> StewardRuleValidator:
    return StewardRuleValidator(
        rules=[StewardRuleRequiredLabelRule(message="steward rule needs an entry"), StewardRuleRequiredCodeRule(message="steward rule needs this field"), StewardRuleColumnLengthRule(max_length=32), StewardRuleCodeLengthRule(max_length=255), StewardRuleRequiredTitleRule(message="steward rule needs a value")],
    )


class StewardRuleStore(Protocol):
    """Keeps steward rules by code."""

    def find(self, code: str) -> StewardRule | None: ...

    def save(self, item: StewardRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardRule]: ...


@dataclass
class MemoryStewardRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardRule]
    order: list[str]

    def find(self, code: str) -> StewardRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardRule) -> None:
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

    def list(self) -> list[StewardRule]:
        out: list[StewardRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_rule_store() -> StewardRuleStore:
    return MemoryStewardRuleStore(items={}, order=[])


@dataclass
class CachedStewardRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardRuleStore
    entries: dict[str, StewardRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardRule]:
        return self.inner.list()


def new_cached_steward_rule_store(inner: MemoryStewardRuleStore, ttl: int, clock: Clock) -> StewardRuleStore:
    return CachedStewardRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardRuleQuery:
    """Selects steward rules. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardRule]) -> list[StewardRule]:
        matched: list[StewardRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_rules(store: StewardRuleStore, query: StewardRuleQuery) -> list[StewardRule]:
    return query.apply(store.list())


@dataclass
class StewardRuleCoordinator:
    """Moves steward rules through their life cycle and keeps a journal of what it did."""

    store: StewardRuleStore
    validator: StewardRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_steward_rule_coordinator(store: StewardRuleStore, clock: Clock) -> StewardRuleCoordinator:
    return StewardRuleCoordinator(store=store, validator=default_steward_rule_validator(), clock=clock, journal=[])


def steward_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_steward_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_steward_rule_code(code: str) -> str:
    """Puts a steward rule code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def merge_steward_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
