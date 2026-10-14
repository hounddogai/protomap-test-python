"""Scheduled expectation claims: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.milestone.check_run_milestone import check_run_milestone_bucket
from acme_data.domains.quality.check_run.milestone.strict_check_run_quota import StrictCheckRunQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ScheduledExpectationClaimStatus(StrEnum):
    """Where a scheduled expectation claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledExpectationClaim:
    """A scheduled expectation claim. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    attempts: int
    drift: float
    margin: float
    expires_at: int
    partition: str
    ends_at: int
    status: ScheduledExpectationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExpectationClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExpectationClaimStatus) -> bool:
        match self.status:
            case ScheduledExpectationClaimStatus.CREATED:
                return next_ == ScheduledExpectationClaimStatus.VALIDATED or next_ == ScheduledExpectationClaimStatus.PUBLISHED
            case ScheduledExpectationClaimStatus.VALIDATED:
                match next_:
                    case ScheduledExpectationClaimStatus.PUBLISHED | ScheduledExpectationClaimStatus.RETIRED:
                        return True
                return False
            case ScheduledExpectationClaimStatus.PUBLISHED:
                return next_ == ScheduledExpectationClaimStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledExpectationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled expectation claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(float(self.expires_at) - self.minimum, 2)

    def copy(self) -> ScheduledExpectationClaim:
        return ScheduledExpectationClaim(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            attempts=self.attempts,
            drift=self.drift,
            margin=self.margin,
            expires_at=self.expires_at,
            partition=self.partition,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_expectation_claim(code: str, label: str) -> ScheduledExpectationClaim:
    """Starts a scheduled expectation claim in status created."""
    return ScheduledExpectationClaim(
        code=code,
        label=label,
        minimum=0.0,
        attempts=0,
        drift=0.0,
        margin=0.0,
        expires_at=0,
        partition="",
        ends_at=0,
        status=ScheduledExpectationClaimStatus.CREATED,
    )


class ScheduledExpectationClaimRule(Protocol):
    """A rule a scheduled expectation claim must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExpectationClaim) -> list[str]: ...


@dataclass
class ScheduledExpectationClaimMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledExpectationClaim) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ScheduledExpectationClaimDriftRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledExpectationClaim) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExpectationClaimRequiredLabelRule:
    message: str

    def check(self, item: ScheduledExpectationClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExpectationClaimRequiredCodeRule:
    message: str

    def check(self, item: ScheduledExpectationClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExpectationClaimCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExpectationClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExpectationClaimAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledExpectationClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ScheduledExpectationClaimValidator:
    """Runs every rule of a scheduled expectation claim."""

    rules: list[ScheduledExpectationClaimRule]

    def validate(self, item: ScheduledExpectationClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExpectationClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExpectationClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_expectation_claim_validator() -> ScheduledExpectationClaimValidator:
    return ScheduledExpectationClaimValidator(
        rules=[ScheduledExpectationClaimMinimumRangeRule(min=3.5, max=1645.9), ScheduledExpectationClaimDriftRangeRule(min=0.1, max=3954.6), ScheduledExpectationClaimRequiredLabelRule(message="scheduled expectation claim needs this field"), ScheduledExpectationClaimRequiredCodeRule(message="scheduled expectation claim needs a value"), ScheduledExpectationClaimCodePrefixRule(prefix="X"), ScheduledExpectationClaimAllowedLabelRule(allowed=["scheduled", "tiered", "primary"])],
    )


class ScheduledExpectationClaimStore(Protocol):
    """Keeps scheduled expectation claims by code."""

    def find(self, code: str) -> ScheduledExpectationClaim | None: ...

    def save(self, item: ScheduledExpectationClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExpectationClaim]: ...


@dataclass
class MemoryScheduledExpectationClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExpectationClaim]
    order: list[str]

    def find(self, code: str) -> ScheduledExpectationClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExpectationClaim) -> None:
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

    def list(self) -> list[ScheduledExpectationClaim]:
        out: list[ScheduledExpectationClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_expectation_claim_store() -> ScheduledExpectationClaimStore:
    return MemoryScheduledExpectationClaimStore(items={}, order=[])


@dataclass
class CachedScheduledExpectationClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExpectationClaimStore
    entries: dict[str, ScheduledExpectationClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExpectationClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExpectationClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExpectationClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExpectationClaim]:
        return self.inner.list()


def new_cached_scheduled_expectation_claim_store(
    inner: MemoryScheduledExpectationClaimStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExpectationClaimStore:
    return CachedScheduledExpectationClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExpectationClaimQuery:
    """Selects scheduled expectation claims. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExpectationClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExpectationClaim]) -> list[ScheduledExpectationClaim]:
        matched: list[ScheduledExpectationClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_expectation_claims(
    store: ScheduledExpectationClaimStore,
    query: ScheduledExpectationClaimQuery,
) -> list[ScheduledExpectationClaim]:
    return query.apply(store.list())


class ScheduledExpectationClaimModifier(Protocol):
    """One step of the scheduled expectation claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExpectationClaim, value: float) -> float: ...


@dataclass
class FlaggedScheduledExpectationClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledExpectationClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelScheduledExpectationClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledExpectationClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledExpectationClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledExpectationClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledExpectationClaimEngine:
    """Runs the scheduled expectation claim steps in order and keeps a trace of each."""

    steps: list[ScheduledExpectationClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledExpectationClaim) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledExpectationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_expectation_claim_engine(flags: Registry) -> ScheduledExpectationClaimEngine:
    return ScheduledExpectationClaimEngine(
        steps=[FlaggedScheduledExpectationClaimAdjuster(flags=flags, flag="scheduled-expectation-claim-global", percent=-8.2), LabelScheduledExpectationClaimAdjuster(factors={"west": 1.12}), PercentScheduledExpectationClaimAdjuster(percent=9.1)],
        trace=[],
        floor=3.2,
        ceiling=29420.7,
    )


@dataclass
class ScheduledExpectationClaimDesk:
    """Moves scheduled expectation claims through their life cycle and keeps a journal of what it did."""

    store: ScheduledExpectationClaimStore
    validator: ScheduledExpectationClaimValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledExpectationClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled expectation claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExpectationClaimStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled expectation claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExpectationClaimStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled expectation claim {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_expectation_claim_desk(
    store: ScheduledExpectationClaimStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledExpectationClaimDesk:
    return ScheduledExpectationClaimDesk(
        store=store,
        validator=default_scheduled_expectation_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_expectation_claim_engine(flags),
    )


def scheduled_expectation_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3370.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3370.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_expectation_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_check_run_quotas_for_claim(items: list[StrictCheckRunQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_scheduled_expectation_claims_from_quota(
    items: list[StrictCheckRunQuota],
) -> list[ScheduledExpectationClaim]:
    out: list[ScheduledExpectationClaim] = []
    for item in items:
        derived = new_scheduled_expectation_claim(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_scheduled_expectation_claim(item: ScheduledExpectationClaim) -> str:
    return check_run_milestone_bucket(item.net_exposure())
