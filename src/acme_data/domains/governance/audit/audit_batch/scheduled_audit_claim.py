"""Scheduled audit claims: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_draft.global_purpose_batch import global_purpose_batch_weight
from acme_data.domains.governance.purpose.purpose_draft.strict_purpose_draft import StrictPurposeDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ScheduledAuditClaimStatus(StrEnum):
    """Where a scheduled audit claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledAuditClaim:
    """A scheduled audit claim. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    job_id: str
    sequence: int
    category: str
    minimum: float
    sample_rate: float
    limit: int
    feature_name: str
    status: ScheduledAuditClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAuditClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledAuditClaimStatus) -> bool:
        match self.status:
            case ScheduledAuditClaimStatus.PROPOSED:
                match next_:
                    case ScheduledAuditClaimStatus.APPROVED:
                        return True
                return False
            case ScheduledAuditClaimStatus.APPROVED:
                return next_ == ScheduledAuditClaimStatus.REJECTED or next_ == ScheduledAuditClaimStatus.WITHDRAWN
            case ScheduledAuditClaimStatus.REJECTED:
                match next_:
                    case ScheduledAuditClaimStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledAuditClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled audit claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_value(self) -> float:
        return round(float(self.limit) - self.floor_value, 2)

    def copy(self) -> ScheduledAuditClaim:
        return ScheduledAuditClaim(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            job_id=self.job_id,
            sequence=self.sequence,
            category=self.category,
            minimum=self.minimum,
            sample_rate=self.sample_rate,
            limit=self.limit,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_audit_claim(code: str, title: str) -> ScheduledAuditClaim:
    """Starts a scheduled audit claim in status proposed."""
    return ScheduledAuditClaim(
        code=code,
        title=title,
        floor_value=0.0,
        job_id="",
        sequence=0,
        category="",
        minimum=0.0,
        sample_rate=0.0,
        limit=0,
        feature_name="",
        status=ScheduledAuditClaimStatus.PROPOSED,
    )


class ScheduledAuditClaimRule(Protocol):
    """A rule a scheduled audit claim must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAuditClaim) -> list[str]: ...


@dataclass
class ScheduledAuditClaimSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledAuditClaim) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledAuditClaimJobIdLengthRule:
    max_length: int

    def check(self, item: ScheduledAuditClaim) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAuditClaimAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: ScheduledAuditClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is blocked"]
        return []


@dataclass
class ScheduledAuditClaimRequiredTitleRule:
    message: str

    def check(self, item: ScheduledAuditClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAuditClaimRequiredJobIdRule:
    message: str

    def check(self, item: ScheduledAuditClaim) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAuditClaimSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledAuditClaim) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledAuditClaimValidator:
    """Runs every rule of a scheduled audit claim."""

    rules: list[ScheduledAuditClaimRule]

    def validate(self, item: ScheduledAuditClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledAuditClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAuditClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_audit_claim_validator() -> ScheduledAuditClaimValidator:
    return ScheduledAuditClaimValidator(
        rules=[ScheduledAuditClaimSampleRateRangeRule(min=4.1, max=2326.4), ScheduledAuditClaimJobIdLengthRule(max_length=3600), ScheduledAuditClaimAllowedFeatureNameRule(allowed=["primary"]), ScheduledAuditClaimRequiredTitleRule(message="scheduled audit claim needs a value"), ScheduledAuditClaimRequiredJobIdRule(message="scheduled audit claim needs a value"), ScheduledAuditClaimSequenceRangeRule(min=80, max=86400)],
    )


class ScheduledAuditClaimStore(Protocol):
    """Keeps scheduled audit claims by code."""

    def find(self, code: str) -> ScheduledAuditClaim | None: ...

    def save(self, item: ScheduledAuditClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAuditClaim]: ...


@dataclass
class MemoryScheduledAuditClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAuditClaim]
    order: list[str]

    def find(self, code: str) -> ScheduledAuditClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAuditClaim) -> None:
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

    def list(self) -> list[ScheduledAuditClaim]:
        out: list[ScheduledAuditClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_audit_claim_store() -> ScheduledAuditClaimStore:
    return MemoryScheduledAuditClaimStore(items={}, order=[])


@dataclass
class CachedScheduledAuditClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAuditClaimStore
    entries: dict[str, ScheduledAuditClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAuditClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAuditClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAuditClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAuditClaim]:
        return self.inner.list()


def new_cached_scheduled_audit_claim_store(
    inner: MemoryScheduledAuditClaimStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAuditClaimStore:
    return CachedScheduledAuditClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAuditClaimQuery:
    """Selects scheduled audit claims. Empty fields match all."""

    category: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAuditClaim) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAuditClaim]) -> list[ScheduledAuditClaim]:
        matched: list[ScheduledAuditClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_audit_claims(
    store: ScheduledAuditClaimStore,
    query: ScheduledAuditClaimQuery,
) -> list[ScheduledAuditClaim]:
    return query.apply(store.list())


class ScheduledAuditClaimModifier(Protocol):
    """One step of the scheduled audit claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledAuditClaim, value: float) -> float: ...


@dataclass
class TieredScheduledAuditClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledAuditClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledAuditClaimFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ScheduledAuditClaim, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class RoundingScheduledAuditClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledAuditClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentScheduledAuditClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledAuditClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledAuditClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledAuditClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledAuditClaimEngine:
    """Runs the scheduled audit claim steps in order and keeps a trace of each."""

    steps: list[ScheduledAuditClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledAuditClaim) -> float:
        current = item.projected_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledAuditClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_audit_claim_engine() -> ScheduledAuditClaimEngine:
    return ScheduledAuditClaimEngine(
        steps=[TieredScheduledAuditClaimAdjuster(bounds=[25.0, 9532.0], rates=[0.81, 0.95]), ScheduledAuditClaimFloorValueOffsetAdjuster(weight=0.99), RoundingScheduledAuditClaimAdjuster(step=0.5), PercentScheduledAuditClaimAdjuster(percent=1.1), CapScheduledAuditClaimAdjuster(cap=30785.0)],
        trace=[],
        floor=2.5,
        ceiling=40487.1,
    )


@dataclass
class ScheduledAuditClaimManager:
    """Moves scheduled audit claims through their life cycle and keeps a journal of what it did."""

    store: ScheduledAuditClaimStore
    validator: ScheduledAuditClaimValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledAuditClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledAuditClaimStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledAuditClaimStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit claim {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_scheduled_audit_claim_manager(store: ScheduledAuditClaimStore, clock: Clock) -> ScheduledAuditClaimManager:
    return ScheduledAuditClaimManager(
        store=store,
        validator=default_scheduled_audit_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_audit_claim_engine(),
    )


def merge_scheduled_audit_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_audit_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78880.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78880.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_audit_claim_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def scheduled_audit_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_purpose_drafts_for_claim(items: list[StrictPurposeDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_audit_claims_from_draft(items: list[StrictPurposeDraft]) -> list[ScheduledAuditClaim]:
    out: list[ScheduledAuditClaim] = []
    for item in items:
        derived = new_scheduled_audit_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_scheduled_audit_claim(item: ScheduledAuditClaim) -> float:
    return global_purpose_batch_weight(3, True)
