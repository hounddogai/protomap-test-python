"""Rolling guardrail policies: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.group.default_guardrail_segment import DefaultGuardrailSegment
from acme_data.domains.experimentation.guardrail.group.strict_guardrail_group import classify_strict_guardrail_group
from acme_data.domains.experimentation.metric.claim.adaptive_metric_segment import AdaptiveMetricSegment
from acme_data.domains.experimentation.metric.claim.metric_claim import metric_claim_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingGuardrailPolicyStatus(StrEnum):
    """Where a rolling guardrail policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingGuardrailPolicy:
    """One rolling guardrail policy, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    visible: bool
    amount: float
    attempts: int
    discount: float
    region: str
    dataset_id: str
    contact_email: str
    cost: float
    status: RollingGuardrailPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingGuardrailPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingGuardrailPolicyStatus) -> bool:
        match self.status:
            case RollingGuardrailPolicyStatus.DRAFT:
                match next_:
                    case RollingGuardrailPolicyStatus.ACTIVE | RollingGuardrailPolicyStatus.SUSPENDED:
                        return True
                return False
            case RollingGuardrailPolicyStatus.PENDING:
                match next_:
                    case RollingGuardrailPolicyStatus.ACTIVE | RollingGuardrailPolicyStatus.SUSPENDED:
                        return True
                return False
            case RollingGuardrailPolicyStatus.ACTIVE:
                return next_ == RollingGuardrailPolicyStatus.SUSPENDED or next_ == RollingGuardrailPolicyStatus.CLOSED
            case RollingGuardrailPolicyStatus.SUSPENDED:
                match next_:
                    case RollingGuardrailPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingGuardrailPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling guardrail policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.amount - self.cost, 2)

    def copy(self) -> RollingGuardrailPolicy:
        return RollingGuardrailPolicy(
            code=self.code,
            title=self.title,
            label=self.label,
            visible=self.visible,
            amount=self.amount,
            attempts=self.attempts,
            discount=self.discount,
            region=self.region,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_guardrail_policy(code: str, title: str) -> RollingGuardrailPolicy:
    """Starts a rolling guardrail policy in status draft."""
    return RollingGuardrailPolicy(
        code=code,
        title=title,
        label="",
        visible=False,
        amount=0.0,
        attempts=0,
        discount=0.0,
        region="",
        dataset_id="",
        contact_email="",
        cost=0.0,
        status=RollingGuardrailPolicyStatus.DRAFT,
    )


class RollingGuardrailPolicyRule(Protocol):
    """A rule a rolling guardrail policy must pass. Check returns its problems, or none."""

    def check(self, item: RollingGuardrailPolicy) -> list[str]: ...


@dataclass
class RollingGuardrailPolicyRequiredCodeRule:
    message: str

    def check(self, item: RollingGuardrailPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGuardrailPolicyRequiredRegionRule:
    message: str

    def check(self, item: RollingGuardrailPolicy) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGuardrailPolicyAmountRangeRule:
    min: float
    max: float

    def check(self, item: RollingGuardrailPolicy) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class RollingGuardrailPolicyAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RollingGuardrailPolicy) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RollingGuardrailPolicyValidator:
    """Runs every rule of a rolling guardrail policy."""

    rules: list[RollingGuardrailPolicyRule]

    def validate(self, item: RollingGuardrailPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingGuardrailPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingGuardrailPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_guardrail_policy_validator() -> RollingGuardrailPolicyValidator:
    return RollingGuardrailPolicyValidator(
        rules=[RollingGuardrailPolicyRequiredCodeRule(message="rolling guardrail policy needs this field"), RollingGuardrailPolicyRequiredRegionRule(message="rolling guardrail policy needs an entry"), RollingGuardrailPolicyAmountRangeRule(min=1.8, max=3930.6), RollingGuardrailPolicyAttemptsRangeRule(min=32, max=80)],
    )


class RollingGuardrailPolicyStore(Protocol):
    """Keeps rolling guardrail policies by code."""

    def find(self, code: str) -> RollingGuardrailPolicy | None: ...

    def save(self, item: RollingGuardrailPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingGuardrailPolicy]: ...


@dataclass
class MemoryRollingGuardrailPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingGuardrailPolicy]
    order: list[str]

    def find(self, code: str) -> RollingGuardrailPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingGuardrailPolicy) -> None:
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

    def list(self) -> list[RollingGuardrailPolicy]:
        out: list[RollingGuardrailPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_guardrail_policy_store() -> RollingGuardrailPolicyStore:
    return MemoryRollingGuardrailPolicyStore(items={}, order=[])


@dataclass
class CachedRollingGuardrailPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingGuardrailPolicyStore
    entries: dict[str, RollingGuardrailPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingGuardrailPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingGuardrailPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingGuardrailPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingGuardrailPolicy]:
        return self.inner.list()


def new_cached_rolling_guardrail_policy_store(
    inner: MemoryRollingGuardrailPolicyStore,
    ttl: int,
    clock: Clock,
) -> RollingGuardrailPolicyStore:
    return CachedRollingGuardrailPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingGuardrailPolicyQuery:
    """Selects rolling guardrail policies. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingGuardrailPolicy) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingGuardrailPolicy]) -> list[RollingGuardrailPolicy]:
        matched: list[RollingGuardrailPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_guardrail_policies(
    store: RollingGuardrailPolicyStore,
    query: RollingGuardrailPolicyQuery,
) -> list[RollingGuardrailPolicy]:
    return query.apply(store.list())


@dataclass
class RollingGuardrailPolicyManager:
    """Moves rolling guardrail policies through their life cycle and keeps a journal of what it did."""

    store: RollingGuardrailPolicyStore
    validator: RollingGuardrailPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingGuardrailPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingGuardrailPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_rolling_guardrail_policy_manager(
    store: RollingGuardrailPolicyStore,
    clock: Clock,
) -> RollingGuardrailPolicyManager:
    return RollingGuardrailPolicyManager(
        store=store,
        validator=default_rolling_guardrail_policy_validator(),
        clock=clock,
        journal=[],
    )


def rolling_guardrail_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def rolling_guardrail_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_default_guardrail_segments_for_policy(items: list[DefaultGuardrailSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_rolling_guardrail_policies_from_segment(
    items: list[DefaultGuardrailSegment],
) -> list[RollingGuardrailPolicy]:
    out: list[RollingGuardrailPolicy] = []
    for item in items:
        derived = new_rolling_guardrail_policy(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_rolling_guardrail_policy(item: RollingGuardrailPolicy) -> str:
    return classify_strict_guardrail_group(item.weighted_total())


def summarize_adaptive_metric_segments_for_policy(items: list[AdaptiveMetricSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_rolling_guardrail_policies_from_segment_extra(
    items: list[AdaptiveMetricSegment],
) -> list[RollingGuardrailPolicy]:
    out: list[RollingGuardrailPolicy] = []
    for item in items:
        derived = new_rolling_guardrail_policy(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_rolling_guardrail_policy(item: RollingGuardrailPolicy) -> str:
    return metric_claim_bucket(item.weighted_total())
