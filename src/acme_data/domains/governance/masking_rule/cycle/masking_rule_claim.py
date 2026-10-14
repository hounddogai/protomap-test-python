"""Masking rule claims: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.baseline.consent_adjustment import ConsentAdjustment
from acme_data.domains.governance.consent.baseline.lenient_consent_rollup import lenient_consent_rollup_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MaskingRuleClaimStatus(StrEnum):
    """Where a masking rule claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRuleClaim:
    """One masking rule claim, with what the planners need to act on it."""

    code: str
    title: str
    active: bool
    timezone: str
    grace_days: int
    name: str
    attributes: dict[str, str]
    model_id: str
    approved: bool
    watermark: int
    quantity: int
    status: MaskingRuleClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleClaimStatus) -> bool:
        match self.status:
            case MaskingRuleClaimStatus.DRAFT:
                match next_:
                    case MaskingRuleClaimStatus.SUSPENDED:
                        return True
                return False
            case MaskingRuleClaimStatus.PENDING:
                return next_ == MaskingRuleClaimStatus.SUSPENDED
            case MaskingRuleClaimStatus.ACTIVE:
                match next_:
                    case MaskingRuleClaimStatus.SUSPENDED | MaskingRuleClaimStatus.CLOSED:
                        return True
                return False
            case MaskingRuleClaimStatus.SUSPENDED:
                match next_:
                    case MaskingRuleClaimStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.quantity) * float(self.watermark), 2)

    def copy(self) -> MaskingRuleClaim:
        return MaskingRuleClaim(
            code=self.code,
            title=self.title,
            active=self.active,
            timezone=self.timezone,
            grace_days=self.grace_days,
            name=self.name,
            attributes=self.attributes,
            model_id=self.model_id,
            approved=self.approved,
            watermark=self.watermark,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_claim(code: str, title: str) -> MaskingRuleClaim:
    """Starts a masking rule claim in status draft."""
    return MaskingRuleClaim(
        code=code,
        title=title,
        active=False,
        timezone="",
        grace_days=0,
        name="",
        attributes={},
        model_id="",
        approved=False,
        watermark=0,
        quantity=0,
        status=MaskingRuleClaimStatus.DRAFT,
    )


class MaskingRuleClaimRule(Protocol):
    """A rule a masking rule claim must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleClaim) -> list[str]: ...


@dataclass
class MaskingRuleClaimRequiredTimezoneRule:
    message: str

    def check(self, item: MaskingRuleClaim) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleClaimCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleClaimTimezoneLengthRule:
    max_length: int

    def check(self, item: MaskingRuleClaim) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleClaimValidator:
    """Runs every rule of a masking rule claim."""

    rules: list[MaskingRuleClaimRule]

    def validate(self, item: MaskingRuleClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_claim_validator() -> MaskingRuleClaimValidator:
    return MaskingRuleClaimValidator(
        rules=[MaskingRuleClaimRequiredTimezoneRule(message="masking rule claim needs this field"), MaskingRuleClaimCodePrefixRule(prefix="OPS"), MaskingRuleClaimTimezoneLengthRule(max_length=255)],
    )


class MaskingRuleClaimStore(Protocol):
    """Keeps masking rule claims by code."""

    def find(self, code: str) -> MaskingRuleClaim | None: ...

    def save(self, item: MaskingRuleClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleClaim]: ...


@dataclass
class MemoryMaskingRuleClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleClaim]
    order: list[str]

    def find(self, code: str) -> MaskingRuleClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleClaim) -> None:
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

    def list(self) -> list[MaskingRuleClaim]:
        out: list[MaskingRuleClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_claim_store() -> MaskingRuleClaimStore:
    return MemoryMaskingRuleClaimStore(items={}, order=[])


@dataclass
class CachedMaskingRuleClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleClaimStore
    entries: dict[str, MaskingRuleClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleClaim]:
        return self.inner.list()


def new_cached_masking_rule_claim_store(
    inner: MemoryMaskingRuleClaimStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleClaimStore:
    return CachedMaskingRuleClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleClaimQuery:
    """Selects masking rule claims. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleClaim]) -> list[MaskingRuleClaim]:
        matched: list[MaskingRuleClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_claims(store: MaskingRuleClaimStore, query: MaskingRuleClaimQuery) -> list[MaskingRuleClaim]:
    return query.apply(store.list())


def masking_rule_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_masking_rule_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def masking_rule_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63181.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63181.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_consent_adjustments_for_claim(items: list[ConsentAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_masking_rule_claims_from_adjustment(items: list[ConsentAdjustment]) -> list[MaskingRuleClaim]:
    out: list[MaskingRuleClaim] = []
    for item in items:
        derived = new_masking_rule_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_masking_rule_claim(item: MaskingRuleClaim) -> str:
    return lenient_consent_rollup_bucket(item.net_total())
