"""Evaluation rules: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.template.global_evaluation_template import GlobalEvaluationTemplate
from acme_data.domains.mlops.evaluation.template.scheduled_evaluation_template import (
    normalize_scheduled_evaluation_template_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class EvaluationRuleStatus(StrEnum):
    """Where a evaluation rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class EvaluationRule:
    """A evaluation rule as the evaluation team keeps it."""

    code: str
    name: str
    weight: float
    column: str
    approved: bool
    updated_at: int
    contact_email: str
    status: EvaluationRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: EvaluationRuleStatus) -> bool:
        match self.status:
            case EvaluationRuleStatus.PROPOSED:
                match next_:
                    case EvaluationRuleStatus.REJECTED | EvaluationRuleStatus.WITHDRAWN:
                        return True
                return False
            case EvaluationRuleStatus.APPROVED:
                return next_ == EvaluationRuleStatus.REJECTED
            case EvaluationRuleStatus.REJECTED:
                return next_ == EvaluationRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: EvaluationRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'evaluation rule'} {self.code}"

    def effective_total(self) -> float:
        return round(self.weight + float(self.updated_at), 2)

    def copy(self) -> EvaluationRule:
        return EvaluationRule(
            code=self.code,
            name=self.name,
            weight=self.weight,
            column=self.column,
            approved=self.approved,
            updated_at=self.updated_at,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_evaluation_rule(code: str, name: str) -> EvaluationRule:
    """Starts a evaluation rule in status proposed."""
    return EvaluationRule(
        code=code,
        name=name,
        weight=0.0,
        column="",
        approved=False,
        updated_at=0,
        contact_email="",
        status=EvaluationRuleStatus.PROPOSED,
    )


class EvaluationRuleRule(Protocol):
    """A rule a evaluation rule must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationRule) -> list[str]: ...


@dataclass
class EvaluationRuleColumnLengthRule:
    max_length: int

    def check(self, item: EvaluationRule) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationRuleNameLengthRule:
    max_length: int

    def check(self, item: EvaluationRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationRuleContactEmailLengthRule:
    max_length: int

    def check(self, item: EvaluationRule) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationRuleRequiredNameRule:
    message: str

    def check(self, item: EvaluationRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationRuleApprovedGuardRule:
    limit: float

    def check(self, item: EvaluationRule) -> list[str]:
        if item.approved and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while approved"]
        return []


@dataclass
class EvaluationRuleValidator:
    """Runs every rule of a evaluation rule."""

    rules: list[EvaluationRuleRule]

    def validate(self, item: EvaluationRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_rule_validator() -> EvaluationRuleValidator:
    return EvaluationRuleValidator(
        rules=[EvaluationRuleColumnLengthRule(max_length=32), EvaluationRuleNameLengthRule(max_length=16), EvaluationRuleContactEmailLengthRule(max_length=32), EvaluationRuleRequiredNameRule(message="evaluation rule needs an entry"), EvaluationRuleApprovedGuardRule(limit=1.3)],
    )


class EvaluationRuleStore(Protocol):
    """Keeps evaluation rules by code."""

    def find(self, code: str) -> EvaluationRule | None: ...

    def save(self, item: EvaluationRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationRule]: ...


@dataclass
class MemoryEvaluationRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationRule]
    order: list[str]

    def find(self, code: str) -> EvaluationRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationRule) -> None:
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

    def list(self) -> list[EvaluationRule]:
        out: list[EvaluationRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_rule_store() -> EvaluationRuleStore:
    return MemoryEvaluationRuleStore(items={}, order=[])


@dataclass
class CachedEvaluationRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationRuleStore
    entries: dict[str, EvaluationRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationRule]:
        return self.inner.list()


def new_cached_evaluation_rule_store(
    inner: MemoryEvaluationRuleStore,
    ttl: int,
    clock: Clock,
) -> EvaluationRuleStore:
    return CachedEvaluationRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationRuleQuery:
    """Selects evaluation rules. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationRule]) -> list[EvaluationRule]:
        matched: list[EvaluationRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_rules(store: EvaluationRuleStore, query: EvaluationRuleQuery) -> list[EvaluationRule]:
    return query.apply(store.list())


@dataclass
class EvaluationRuleView:
    """How screens and exports show a evaluation rule."""

    code: str
    name: str
    weight: str
    column: str
    approved: str
    updated_at_text: str
    contact_email: str
    status_label: str


def to_evaluation_rule_view(item: EvaluationRule) -> EvaluationRuleView:
    return EvaluationRuleView(
        code=item.code,
        name=item.name,
        weight=format(item.weight, ".2f"),
        column=item.column,
        approved=f"{item.approved}",
        updated_at_text=str(item.updated_at),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_rule_views(items: list[EvaluationRule]) -> list[EvaluationRuleView]:
    views: list[EvaluationRuleView] = []
    for item in items:
        views.append(to_evaluation_rule_view(item))
    return views


def sum_evaluation_rule_view(view: EvaluationRuleView) -> float:
    parsed_weight = float(view.weight)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_weight + float(parsed_updated_at)


@dataclass
class EvaluationRuleDesk:
    """Moves evaluation rules through their life cycle and keeps a journal of what it did."""

    store: EvaluationRuleStore
    validator: EvaluationRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_evaluation_rule_desk(store: EvaluationRuleStore, clock: Clock) -> EvaluationRuleDesk:
    return EvaluationRuleDesk(store=store, validator=default_evaluation_rule_validator(), clock=clock, journal=[])


def evaluation_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def evaluation_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95675.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95675.0:
            break
        spent += amount
        accepted += 1
    return accepted


def evaluation_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_evaluation_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_evaluation_templates_for_rule(items: list[GlobalEvaluationTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_evaluation_rules_from_template(items: list[GlobalEvaluationTemplate]) -> list[EvaluationRule]:
    out: list[EvaluationRule] = []
    for item in items:
        derived = new_evaluation_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_evaluation_rule(item: EvaluationRule) -> str:
    return normalize_scheduled_evaluation_template_code(item.code)
