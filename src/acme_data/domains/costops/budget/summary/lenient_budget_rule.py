"""Lenient budget rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LenientBudgetRuleStatus(StrEnum):
    """Where a lenient budget rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientBudgetRule:
    """One lenient budget rule, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    channel: str
    job_id: str
    quantity: int
    status: LenientBudgetRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientBudgetRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientBudgetRuleStatus) -> bool:
        match self.status:
            case LenientBudgetRuleStatus.PROPOSED:
                return next_ == LenientBudgetRuleStatus.APPROVED or next_ == LenientBudgetRuleStatus.WITHDRAWN
            case LenientBudgetRuleStatus.APPROVED:
                return next_ == LenientBudgetRuleStatus.WITHDRAWN
            case LenientBudgetRuleStatus.REJECTED:
                return next_ == LenientBudgetRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientBudgetRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient budget rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient budget rule'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> LenientBudgetRule:
        return LenientBudgetRule(
            code=self.code,
            label=self.label,
            segment=self.segment,
            channel=self.channel,
            job_id=self.job_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_budget_rule(code: str, label: str) -> LenientBudgetRule:
    """Starts a lenient budget rule in status proposed."""
    return LenientBudgetRule(
        code=code,
        label=label,
        segment="",
        channel="",
        job_id="",
        quantity=0,
        status=LenientBudgetRuleStatus.PROPOSED,
    )


class LenientBudgetRuleRule(Protocol):
    """A rule a lenient budget rule must pass. Check returns its problems, or none."""

    def check(self, item: LenientBudgetRule) -> list[str]: ...


@dataclass
class LenientBudgetRuleRequiredLabelRule:
    message: str

    def check(self, item: LenientBudgetRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetRuleChannelLengthRule:
    max_length: int

    def check(self, item: LenientBudgetRule) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBudgetRuleRequiredChannelRule:
    message: str

    def check(self, item: LenientBudgetRule) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetRuleRequiredCodeRule:
    message: str

    def check(self, item: LenientBudgetRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetRuleSegmentLengthRule:
    max_length: int

    def check(self, item: LenientBudgetRule) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBudgetRuleValidator:
    """Runs every rule of a lenient budget rule."""

    rules: list[LenientBudgetRuleRule]

    def validate(self, item: LenientBudgetRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientBudgetRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientBudgetRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_budget_rule_validator() -> LenientBudgetRuleValidator:
    return LenientBudgetRuleValidator(
        rules=[LenientBudgetRuleRequiredLabelRule(message="lenient budget rule needs this field"), LenientBudgetRuleChannelLengthRule(max_length=1000), LenientBudgetRuleRequiredChannelRule(message="lenient budget rule needs a value"), LenientBudgetRuleRequiredCodeRule(message="lenient budget rule needs an entry"), LenientBudgetRuleSegmentLengthRule(max_length=255)],
    )


class LenientBudgetRuleStore(Protocol):
    """Keeps lenient budget rules by code."""

    def find(self, code: str) -> LenientBudgetRule | None: ...

    def save(self, item: LenientBudgetRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientBudgetRule]: ...


@dataclass
class MemoryLenientBudgetRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientBudgetRule]
    order: list[str]

    def find(self, code: str) -> LenientBudgetRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientBudgetRule) -> None:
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

    def list(self) -> list[LenientBudgetRule]:
        out: list[LenientBudgetRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_budget_rule_store() -> LenientBudgetRuleStore:
    return MemoryLenientBudgetRuleStore(items={}, order=[])


@dataclass
class CachedLenientBudgetRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientBudgetRuleStore
    entries: dict[str, LenientBudgetRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientBudgetRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientBudgetRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientBudgetRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientBudgetRule]:
        return self.inner.list()


def new_cached_lenient_budget_rule_store(
    inner: MemoryLenientBudgetRuleStore,
    ttl: int,
    clock: Clock,
) -> LenientBudgetRuleStore:
    return CachedLenientBudgetRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LenientBudgetRuleQuery:
    """Selects lenient budget rules. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientBudgetRule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientBudgetRule]) -> list[LenientBudgetRule]:
        matched: list[LenientBudgetRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_budget_rules(
    store: LenientBudgetRuleStore,
    query: LenientBudgetRuleQuery,
) -> list[LenientBudgetRule]:
    return query.apply(store.list())


@dataclass
class LenientBudgetRuleView:
    """How screens and exports show a lenient budget rule."""

    code: str
    label: str
    segment: str
    channel_text: str
    job_id_text: str
    quantity_text: str
    status_label: str


def to_lenient_budget_rule_view(item: LenientBudgetRule) -> LenientBudgetRuleView:
    return LenientBudgetRuleView(
        code=item.code,
        label=item.label,
        segment=truncate(item.segment, 64),
        channel_text=item.channel,
        job_id_text=truncate(item.job_id, 40),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_budget_rule_views(items: list[LenientBudgetRule]) -> list[LenientBudgetRuleView]:
    views: list[LenientBudgetRuleView] = []
    for item in items:
        views.append(to_lenient_budget_rule_view(item))
    return views


def sum_lenient_budget_rule_view(view: LenientBudgetRuleView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class LenientBudgetRuleWorkflow:
    """Moves lenient budget rules through their life cycle and keeps a journal of what it did."""

    store: LenientBudgetRuleStore
    validator: LenientBudgetRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient budget rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientBudgetRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient budget rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientBudgetRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_lenient_budget_rule_workflow(store: LenientBudgetRuleStore, clock: Clock) -> LenientBudgetRuleWorkflow:
    return LenientBudgetRuleWorkflow(
        store=store,
        validator=default_lenient_budget_rule_validator(),
        clock=clock,
        journal=[],
    )


def lenient_budget_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def lenient_budget_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_budget_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_budget_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57846.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57846.0:
            break
        spent += amount
        accepted += 1
    return accepted
