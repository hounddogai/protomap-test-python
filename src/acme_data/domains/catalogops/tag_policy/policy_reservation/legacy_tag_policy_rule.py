"""Legacy tag policy rules: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.policy.fallback_certification_policy import (
    normalize_fallback_certification_policy_code,
)
from acme_data.domains.catalogops.certification.policy.global_certification_notice import GlobalCertificationNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LegacyTagPolicyRuleStatus(StrEnum):
    """Where a legacy tag policy rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyTagPolicyRule:
    """One legacy tag policy rule, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    partition: str
    contact_email: str
    window_days: int
    capacity: int
    schema_version: int
    grace_days: int
    sample_rate: float
    bytes_scanned: int
    status: LegacyTagPolicyRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTagPolicyRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyTagPolicyRuleStatus) -> bool:
        match self.status:
            case LegacyTagPolicyRuleStatus.DRAFT:
                return next_ == LegacyTagPolicyRuleStatus.ACTIVE or next_ == LegacyTagPolicyRuleStatus.CLOSED
            case LegacyTagPolicyRuleStatus.PENDING:
                return next_ == LegacyTagPolicyRuleStatus.SUSPENDED
            case LegacyTagPolicyRuleStatus.ACTIVE:
                match next_:
                    case LegacyTagPolicyRuleStatus.SUSPENDED | LegacyTagPolicyRuleStatus.CLOSED:
                        return True
                return False
            case LegacyTagPolicyRuleStatus.SUSPENDED:
                match next_:
                    case LegacyTagPolicyRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTagPolicyRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy tag policy rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(float(self.grace_days) + float(self.bytes_scanned), 2)

    def copy(self) -> LegacyTagPolicyRule:
        return LegacyTagPolicyRule(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            partition=self.partition,
            contact_email=self.contact_email,
            window_days=self.window_days,
            capacity=self.capacity,
            schema_version=self.schema_version,
            grace_days=self.grace_days,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_tag_policy_rule(code: str, name: str) -> LegacyTagPolicyRule:
    """Starts a legacy tag policy rule in status draft."""
    return LegacyTagPolicyRule(
        code=code,
        name=name,
        feature_name="",
        partition="",
        contact_email="",
        window_days=0,
        capacity=0,
        schema_version=0,
        grace_days=0,
        sample_rate=0.0,
        bytes_scanned=0,
        status=LegacyTagPolicyRuleStatus.DRAFT,
    )


class LegacyTagPolicyRuleRule(Protocol):
    """A rule a legacy tag policy rule must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTagPolicyRule) -> list[str]: ...


@dataclass
class LegacyTagPolicyRulePartitionLengthRule:
    max_length: int

    def check(self, item: LegacyTagPolicyRule) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTagPolicyRuleRequiredNameRule:
    message: str

    def check(self, item: LegacyTagPolicyRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyRuleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyTagPolicyRule) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTagPolicyRuleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyTagPolicyRule) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTagPolicyRuleValidator:
    """Runs every rule of a legacy tag policy rule."""

    rules: list[LegacyTagPolicyRuleRule]

    def validate(self, item: LegacyTagPolicyRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTagPolicyRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTagPolicyRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_tag_policy_rule_validator() -> LegacyTagPolicyRuleValidator:
    return LegacyTagPolicyRuleValidator(
        rules=[LegacyTagPolicyRulePartitionLengthRule(max_length=80), LegacyTagPolicyRuleRequiredNameRule(message="legacy tag policy rule needs an entry"), LegacyTagPolicyRuleWindowDaysRangeRule(min=80, max=86400), LegacyTagPolicyRuleSchemaVersionRangeRule(min=1000, max=86400)],
    )


class LegacyTagPolicyRuleStore(Protocol):
    """Keeps legacy tag policy rules by code."""

    def find(self, code: str) -> LegacyTagPolicyRule | None: ...

    def save(self, item: LegacyTagPolicyRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTagPolicyRule]: ...


@dataclass
class MemoryLegacyTagPolicyRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTagPolicyRule]
    order: list[str]

    def find(self, code: str) -> LegacyTagPolicyRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTagPolicyRule) -> None:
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

    def list(self) -> list[LegacyTagPolicyRule]:
        out: list[LegacyTagPolicyRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_tag_policy_rule_store() -> LegacyTagPolicyRuleStore:
    return MemoryLegacyTagPolicyRuleStore(items={}, order=[])


@dataclass
class CachedLegacyTagPolicyRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTagPolicyRuleStore
    entries: dict[str, LegacyTagPolicyRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTagPolicyRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTagPolicyRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTagPolicyRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTagPolicyRule]:
        return self.inner.list()


def new_cached_legacy_tag_policy_rule_store(
    inner: MemoryLegacyTagPolicyRuleStore,
    ttl: int,
    clock: Clock,
) -> LegacyTagPolicyRuleStore:
    return CachedLegacyTagPolicyRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTagPolicyRuleQuery:
    """Selects legacy tag policy rules. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTagPolicyRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTagPolicyRule]) -> list[LegacyTagPolicyRule]:
        matched: list[LegacyTagPolicyRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_tag_policy_rules(
    store: LegacyTagPolicyRuleStore,
    query: LegacyTagPolicyRuleQuery,
) -> list[LegacyTagPolicyRule]:
    return query.apply(store.list())


@dataclass
class LegacyTagPolicyRuleView:
    """How screens and exports show a legacy tag policy rule."""

    code: str
    name: str
    feature_name: str
    partition: str
    contact_email: str
    window_days: str
    capacity: str
    schema_version: str
    grace_days: str
    sample_rate: str
    bytes_scanned_text: str
    status_label: str


def to_legacy_tag_policy_rule_view(item: LegacyTagPolicyRule) -> LegacyTagPolicyRuleView:
    return LegacyTagPolicyRuleView(
        code=item.code,
        name=item.name,
        feature_name=item.feature_name,
        partition=item.partition,
        contact_email=item.contact_email,
        window_days=str(item.window_days),
        capacity=str(item.capacity),
        schema_version=str(item.schema_version),
        grace_days=str(item.grace_days),
        sample_rate=format(item.sample_rate, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_tag_policy_rule_views(items: list[LegacyTagPolicyRule]) -> list[LegacyTagPolicyRuleView]:
    views: list[LegacyTagPolicyRuleView] = []
    for item in items:
        views.append(to_legacy_tag_policy_rule_view(item))
    return views


def sum_legacy_tag_policy_rule_view(view: LegacyTagPolicyRuleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_capacity = int(view.capacity)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_window_days) + float(parsed_capacity) + float(parsed_schema_version)


@dataclass
class LegacyTagPolicyRuleCoordinator:
    """Moves legacy tag policy rules through their life cycle and keeps a journal of what it did."""

    store: LegacyTagPolicyRuleStore
    validator: LegacyTagPolicyRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTagPolicyRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTagPolicyRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_legacy_tag_policy_rule_coordinator(
    store: LegacyTagPolicyRuleStore,
    clock: Clock,
) -> LegacyTagPolicyRuleCoordinator:
    return LegacyTagPolicyRuleCoordinator(
        store=store,
        validator=default_legacy_tag_policy_rule_validator(),
        clock=clock,
        journal=[],
    )


def legacy_tag_policy_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_tag_policy_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9642.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9642.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_tag_policy_rule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_global_certification_notices_for_rule(items: list[GlobalCertificationNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_legacy_tag_policy_rules_from_notice(items: list[GlobalCertificationNotice]) -> list[LegacyTagPolicyRule]:
    out: list[LegacyTagPolicyRule] = []
    for item in items:
        derived = new_legacy_tag_policy_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_legacy_tag_policy_rule(item: LegacyTagPolicyRule) -> str:
    return normalize_fallback_certification_policy_code(item.code)
