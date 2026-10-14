"""Dead letter groups: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.override_item.default_dead_letter_estimate import (
    default_dead_letter_estimate_weight,
)
from acme_data.domains.streaming.dead_letter.override_item.global_dead_letter_review import GlobalDeadLetterReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DeadLetterGroupStatus(StrEnum):
    """Where a dead letter group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeadLetterGroup:
    """A dead letter group as the dead letter team keeps it."""

    code: str
    label: str
    budget: float
    rate: float
    threshold: float
    floor_value: float
    drift: float
    amount: float
    partition: str
    locale: str
    column: str
    status: DeadLetterGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeadLetterGroupStatus) -> bool:
        match self.status:
            case DeadLetterGroupStatus.PROPOSED:
                match next_:
                    case DeadLetterGroupStatus.REJECTED | DeadLetterGroupStatus.WITHDRAWN:
                        return True
                return False
            case DeadLetterGroupStatus.APPROVED:
                return next_ == DeadLetterGroupStatus.REJECTED
            case DeadLetterGroupStatus.REJECTED:
                match next_:
                    case DeadLetterGroupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'dead letter group'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.amount + self.drift, 2)

    def copy(self) -> DeadLetterGroup:
        return DeadLetterGroup(
            code=self.code,
            label=self.label,
            budget=self.budget,
            rate=self.rate,
            threshold=self.threshold,
            floor_value=self.floor_value,
            drift=self.drift,
            amount=self.amount,
            partition=self.partition,
            locale=self.locale,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_dead_letter_group(code: str, label: str) -> DeadLetterGroup:
    """Starts a dead letter group in status proposed."""
    return DeadLetterGroup(
        code=code,
        label=label,
        budget=0.0,
        rate=0.0,
        threshold=0.0,
        floor_value=0.0,
        drift=0.0,
        amount=0.0,
        partition="",
        locale="",
        column="",
        status=DeadLetterGroupStatus.PROPOSED,
    )


class DeadLetterGroupRule(Protocol):
    """A rule a dead letter group must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterGroup) -> list[str]: ...


@dataclass
class DeadLetterGroupRequiredLabelRule:
    message: str

    def check(self, item: DeadLetterGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterGroupRateRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterGroup) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterGroupRequiredLocaleRule:
    message: str

    def check(self, item: DeadLetterGroup) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterGroupBudgetRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterGroup) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterGroupRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterGroupValidator:
    """Runs every rule of a dead letter group."""

    rules: list[DeadLetterGroupRule]

    def validate(self, item: DeadLetterGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_group_validator() -> DeadLetterGroupValidator:
    return DeadLetterGroupValidator(
        rules=[DeadLetterGroupRequiredLabelRule(message="dead letter group needs this field"), DeadLetterGroupRateRangeRule(min=7.4, max=2980.7), DeadLetterGroupRequiredLocaleRule(message="dead letter group needs a value"), DeadLetterGroupBudgetRangeRule(min=5.9, max=2558.0), DeadLetterGroupRequiredCodeRule(message="dead letter group needs this field")],
    )


class DeadLetterGroupStore(Protocol):
    """Keeps dead letter groups by code."""

    def find(self, code: str) -> DeadLetterGroup | None: ...

    def save(self, item: DeadLetterGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterGroup]: ...


@dataclass
class MemoryDeadLetterGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterGroup]
    order: list[str]

    def find(self, code: str) -> DeadLetterGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterGroup) -> None:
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

    def list(self) -> list[DeadLetterGroup]:
        out: list[DeadLetterGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_group_store() -> DeadLetterGroupStore:
    return MemoryDeadLetterGroupStore(items={}, order=[])


@dataclass
class CachedDeadLetterGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterGroupStore
    entries: dict[str, DeadLetterGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterGroup]:
        return self.inner.list()


def new_cached_dead_letter_group_store(
    inner: MemoryDeadLetterGroupStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterGroupStore:
    return CachedDeadLetterGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterGroupQuery:
    """Selects dead letter groups. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterGroup) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterGroup]) -> list[DeadLetterGroup]:
        matched: list[DeadLetterGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_groups(store: DeadLetterGroupStore, query: DeadLetterGroupQuery) -> list[DeadLetterGroup]:
    return query.apply(store.list())


@dataclass
class DeadLetterGroupView:
    """How screens and exports show a dead letter group."""

    code: str
    label_text: str
    budget: str
    rate: str
    threshold: str
    floor_value_text: str
    drift: str
    amount_text: str
    partition: str
    locale: str
    column: str
    status_label: str


def to_dead_letter_group_view(item: DeadLetterGroup) -> DeadLetterGroupView:
    return DeadLetterGroupView(
        code=item.code,
        label_text=item.label,
        budget=format(item.budget, ".2f"),
        rate=format(item.rate, ".2f"),
        threshold=format(item.threshold, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        drift=format(item.drift, ".2f"),
        amount_text=format(item.amount, ".2f"),
        partition=truncate(item.partition, 120),
        locale=item.locale,
        column=truncate(item.column, 120),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_group_views(items: list[DeadLetterGroup]) -> list[DeadLetterGroupView]:
    views: list[DeadLetterGroupView] = []
    for item in items:
        views.append(to_dead_letter_group_view(item))
    return views


def sum_dead_letter_group_view(view: DeadLetterGroupView) -> float:
    parsed_budget = float(view.budget)
    parsed_rate = float(view.rate)
    parsed_threshold = float(view.threshold)
    return parsed_budget + parsed_rate + parsed_threshold


@dataclass
class DeadLetterGroupManager:
    """Moves dead letter groups through their life cycle and keeps a journal of what it did."""

    store: DeadLetterGroupStore
    validator: DeadLetterGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter group {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterGroupStatus.WITHDRAWN)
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


def new_dead_letter_group_manager(store: DeadLetterGroupStore, clock: Clock) -> DeadLetterGroupManager:
    return DeadLetterGroupManager(
        store=store,
        validator=default_dead_letter_group_validator(),
        clock=clock,
        journal=[],
    )


def dead_letter_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_dead_letter_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def dead_letter_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def dead_letter_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_dead_letter_reviews_for_group(items: list[GlobalDeadLetterReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_dead_letter_groups_from_review(items: list[GlobalDeadLetterReview]) -> list[DeadLetterGroup]:
    out: list[DeadLetterGroup] = []
    for item in items:
        derived = new_dead_letter_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_dead_letter_group(item: DeadLetterGroup) -> float:
    return default_dead_letter_estimate_weight(3, True)
