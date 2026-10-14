"""Manual masking rule plans: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.segment.access_request_segment import (
    normalize_access_request_segment_code,
)
from acme_data.domains.governance.access_request.segment.fallback_access_request_schedule import (
    FallbackAccessRequestSchedule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualMaskingRulePlanStatus(StrEnum):
    """Where a manual masking rule plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualMaskingRulePlan:
    """One manual masking rule plan, with what the planners need to act on it."""

    code: str
    name: str
    grace_days: int
    attributes: dict[str, str]
    updated_at: int
    ends_at: int
    drift: float
    currency: str
    status: ManualMaskingRulePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMaskingRulePlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualMaskingRulePlanStatus) -> bool:
        match self.status:
            case ManualMaskingRulePlanStatus.OPEN:
                match next_:
                    case ManualMaskingRulePlanStatus.IN_REVIEW | ManualMaskingRulePlanStatus.RESOLVED:
                        return True
                return False
            case ManualMaskingRulePlanStatus.IN_REVIEW:
                return next_ == ManualMaskingRulePlanStatus.RESOLVED or next_ == ManualMaskingRulePlanStatus.ARCHIVED
            case ManualMaskingRulePlanStatus.RESOLVED:
                match next_:
                    case ManualMaskingRulePlanStatus.REOPENED:
                        return True
                return False
            case ManualMaskingRulePlanStatus.REOPENED:
                return next_ == ManualMaskingRulePlanStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualMaskingRulePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual masking rule plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.ends_at) + float(self.grace_days), 2)

    def copy(self) -> ManualMaskingRulePlan:
        return ManualMaskingRulePlan(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            attributes=self.attributes,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            drift=self.drift,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_masking_rule_plan(code: str, name: str) -> ManualMaskingRulePlan:
    """Starts a manual masking rule plan in status open."""
    return ManualMaskingRulePlan(
        code=code,
        name=name,
        grace_days=0,
        attributes={},
        updated_at=0,
        ends_at=0,
        drift=0.0,
        currency="",
        status=ManualMaskingRulePlanStatus.OPEN,
    )


class ManualMaskingRulePlanRule(Protocol):
    """A rule a manual masking rule plan must pass. Check returns its problems, or none."""

    def check(self, item: ManualMaskingRulePlan) -> list[str]: ...


@dataclass
class ManualMaskingRulePlanCodeLengthRule:
    max_length: int

    def check(self, item: ManualMaskingRulePlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMaskingRulePlanRequiredNameRule:
    message: str

    def check(self, item: ManualMaskingRulePlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMaskingRulePlanRequiredCurrencyRule:
    message: str

    def check(self, item: ManualMaskingRulePlan) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMaskingRulePlanCodePrefixRule:
    prefix: str

    def check(self, item: ManualMaskingRulePlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualMaskingRulePlanEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualMaskingRulePlan) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ManualMaskingRulePlanValidator:
    """Runs every rule of a manual masking rule plan."""

    rules: list[ManualMaskingRulePlanRule]

    def validate(self, item: ManualMaskingRulePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualMaskingRulePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMaskingRulePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_masking_rule_plan_validator() -> ManualMaskingRulePlanValidator:
    return ManualMaskingRulePlanValidator(
        rules=[ManualMaskingRulePlanCodeLengthRule(max_length=16), ManualMaskingRulePlanRequiredNameRule(message="manual masking rule plan needs an entry"), ManualMaskingRulePlanRequiredCurrencyRule(message="manual masking rule plan needs an entry"), ManualMaskingRulePlanCodePrefixRule(prefix="REF"), ManualMaskingRulePlanEndsAtRangeRule(min=80, max=255)],
    )


class ManualMaskingRulePlanStore(Protocol):
    """Keeps manual masking rule plans by code."""

    def find(self, code: str) -> ManualMaskingRulePlan | None: ...

    def save(self, item: ManualMaskingRulePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMaskingRulePlan]: ...


@dataclass
class MemoryManualMaskingRulePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMaskingRulePlan]
    order: list[str]

    def find(self, code: str) -> ManualMaskingRulePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMaskingRulePlan) -> None:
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

    def list(self) -> list[ManualMaskingRulePlan]:
        out: list[ManualMaskingRulePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_masking_rule_plan_store() -> ManualMaskingRulePlanStore:
    return MemoryManualMaskingRulePlanStore(items={}, order=[])


@dataclass
class CachedManualMaskingRulePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMaskingRulePlanStore
    entries: dict[str, ManualMaskingRulePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMaskingRulePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMaskingRulePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMaskingRulePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMaskingRulePlan]:
        return self.inner.list()


def new_cached_manual_masking_rule_plan_store(
    inner: MemoryManualMaskingRulePlanStore,
    ttl: int,
    clock: Clock,
) -> ManualMaskingRulePlanStore:
    return CachedManualMaskingRulePlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMaskingRulePlanQuery:
    """Selects manual masking rule plans. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMaskingRulePlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMaskingRulePlan]) -> list[ManualMaskingRulePlan]:
        matched: list[ManualMaskingRulePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_masking_rule_plans(
    store: ManualMaskingRulePlanStore,
    query: ManualMaskingRulePlanQuery,
) -> list[ManualMaskingRulePlan]:
    return query.apply(store.list())


@dataclass
class ManualMaskingRulePlanDesk:
    """Moves manual masking rule plans through their life cycle and keeps a journal of what it did."""

    store: ManualMaskingRulePlanStore
    validator: ManualMaskingRulePlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual masking rule plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualMaskingRulePlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual masking rule plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualMaskingRulePlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_manual_masking_rule_plan_desk(store: ManualMaskingRulePlanStore, clock: Clock) -> ManualMaskingRulePlanDesk:
    return ManualMaskingRulePlanDesk(
        store=store,
        validator=default_manual_masking_rule_plan_validator(),
        clock=clock,
        journal=[],
    )


def probe_manual_masking_rule_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-masking-rule-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_masking_rule_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def manual_masking_rule_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60369.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60369.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_access_request_schedules_for_plan(
    items: list[FallbackAccessRequestSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_manual_masking_rule_plans_from_schedule(
    items: list[FallbackAccessRequestSchedule],
) -> list[ManualMaskingRulePlan]:
    out: list[ManualMaskingRulePlan] = []
    for item in items:
        derived = new_manual_masking_rule_plan(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_manual_masking_rule_plan(item: ManualMaskingRulePlan) -> str:
    return normalize_access_request_segment_code(item.code)
