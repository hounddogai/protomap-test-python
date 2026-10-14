"""Pending feature view claims: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PendingFeatureViewClaimStatus(StrEnum):
    """Where a pending feature view claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingFeatureViewClaim:
    """A pending feature view claim as the feature view team keeps it."""

    code: str
    title: str
    partition: str
    contact_email: str
    capacity: int
    limit: int
    external_ref: str
    summary: str
    status: PendingFeatureViewClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingFeatureViewClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingFeatureViewClaimStatus) -> bool:
        match self.status:
            case PendingFeatureViewClaimStatus.OPEN:
                return next_ == PendingFeatureViewClaimStatus.IN_REVIEW or next_ == PendingFeatureViewClaimStatus.REOPENED
            case PendingFeatureViewClaimStatus.IN_REVIEW:
                return next_ == PendingFeatureViewClaimStatus.RESOLVED or next_ == PendingFeatureViewClaimStatus.REOPENED
            case PendingFeatureViewClaimStatus.RESOLVED:
                match next_:
                    case PendingFeatureViewClaimStatus.ARCHIVED:
                        return True
                return False
            case PendingFeatureViewClaimStatus.REOPENED:
                match next_:
                    case PendingFeatureViewClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingFeatureViewClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending feature view claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.capacity) + float(self.limit), 2)

    def copy(self) -> PendingFeatureViewClaim:
        return PendingFeatureViewClaim(
            code=self.code,
            title=self.title,
            partition=self.partition,
            contact_email=self.contact_email,
            capacity=self.capacity,
            limit=self.limit,
            external_ref=self.external_ref,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_feature_view_claim(code: str, title: str) -> PendingFeatureViewClaim:
    """Starts a pending feature view claim in status open."""
    return PendingFeatureViewClaim(
        code=code,
        title=title,
        partition="",
        contact_email="",
        capacity=0,
        limit=0,
        external_ref="",
        summary="",
        status=PendingFeatureViewClaimStatus.OPEN,
    )


class PendingFeatureViewClaimRule(Protocol):
    """A rule a pending feature view claim must pass. Check returns its problems, or none."""

    def check(self, item: PendingFeatureViewClaim) -> list[str]: ...


@dataclass
class PendingFeatureViewClaimTitleLengthRule:
    max_length: int

    def check(self, item: PendingFeatureViewClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingFeatureViewClaimContactEmailLengthRule:
    max_length: int

    def check(self, item: PendingFeatureViewClaim) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingFeatureViewClaimPartitionLengthRule:
    max_length: int

    def check(self, item: PendingFeatureViewClaim) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingFeatureViewClaimCodeLengthRule:
    max_length: int

    def check(self, item: PendingFeatureViewClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingFeatureViewClaimRequiredContactEmailRule:
    message: str

    def check(self, item: PendingFeatureViewClaim) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingFeatureViewClaimCapacityRangeRule:
    min: int
    max: int

    def check(self, item: PendingFeatureViewClaim) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingFeatureViewClaimValidator:
    """Runs every rule of a pending feature view claim."""

    rules: list[PendingFeatureViewClaimRule]

    def validate(self, item: PendingFeatureViewClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingFeatureViewClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingFeatureViewClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_feature_view_claim_validator() -> PendingFeatureViewClaimValidator:
    return PendingFeatureViewClaimValidator(
        rules=[PendingFeatureViewClaimTitleLengthRule(max_length=16), PendingFeatureViewClaimContactEmailLengthRule(max_length=16), PendingFeatureViewClaimPartitionLengthRule(max_length=3600), PendingFeatureViewClaimCodeLengthRule(max_length=120), PendingFeatureViewClaimRequiredContactEmailRule(message="pending feature view claim needs an entry"), PendingFeatureViewClaimCapacityRangeRule(min=16, max=16)],
    )


class PendingFeatureViewClaimStore(Protocol):
    """Keeps pending feature view claims by code."""

    def find(self, code: str) -> PendingFeatureViewClaim | None: ...

    def save(self, item: PendingFeatureViewClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingFeatureViewClaim]: ...


@dataclass
class MemoryPendingFeatureViewClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingFeatureViewClaim]
    order: list[str]

    def find(self, code: str) -> PendingFeatureViewClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingFeatureViewClaim) -> None:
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

    def list(self) -> list[PendingFeatureViewClaim]:
        out: list[PendingFeatureViewClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_feature_view_claim_store() -> PendingFeatureViewClaimStore:
    return MemoryPendingFeatureViewClaimStore(items={}, order=[])


@dataclass
class CachedPendingFeatureViewClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingFeatureViewClaimStore
    entries: dict[str, PendingFeatureViewClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingFeatureViewClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingFeatureViewClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingFeatureViewClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingFeatureViewClaim]:
        return self.inner.list()


def new_cached_pending_feature_view_claim_store(
    inner: MemoryPendingFeatureViewClaimStore,
    ttl: int,
    clock: Clock,
) -> PendingFeatureViewClaimStore:
    return CachedPendingFeatureViewClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingFeatureViewClaimQuery:
    """Selects pending feature view claims. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingFeatureViewClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingFeatureViewClaim]) -> list[PendingFeatureViewClaim]:
        matched: list[PendingFeatureViewClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_feature_view_claims(
    store: PendingFeatureViewClaimStore,
    query: PendingFeatureViewClaimQuery,
) -> list[PendingFeatureViewClaim]:
    return query.apply(store.list())


class PendingFeatureViewClaimModifier(Protocol):
    """One step of the pending feature view claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingFeatureViewClaim, value: float) -> float: ...


@dataclass
class FlaggedPendingFeatureViewClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingFeatureViewClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingFeatureViewClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingFeatureViewClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitlePendingFeatureViewClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingFeatureViewClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingFeatureViewClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingFeatureViewClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingFeatureViewClaimEngine:
    """Runs the pending feature view claim steps in order and keeps a trace of each."""

    steps: list[PendingFeatureViewClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingFeatureViewClaim) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PendingFeatureViewClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_feature_view_claim_engine(flags: Registry) -> PendingFeatureViewClaimEngine:
    return PendingFeatureViewClaimEngine(
        steps=[FlaggedPendingFeatureViewClaimAdjuster(flags=flags, flag="pending-feature-view-claim-batched", percent=-4.8), TieredPendingFeatureViewClaimAdjuster(bounds=[1738.0, 4856.0, 5565.0, 7444.0], rates=[1.06, 0.89, 0.83, 1.18]), TitlePendingFeatureViewClaimAdjuster(factors={"online": 1.12, "west": 1.33, "central": 0.76}), RoundingPendingFeatureViewClaimAdjuster(step=0.1)],
        trace=[],
        floor=4.7,
        ceiling=99497.3,
    )


@dataclass
class PendingFeatureViewClaimView:
    """How screens and exports show a pending feature view claim."""

    code_text: str
    title: str
    partition: str
    contact_email: str
    capacity: str
    limit: str
    external_ref: str
    summary: str
    status_label: str


def to_pending_feature_view_claim_view(item: PendingFeatureViewClaim) -> PendingFeatureViewClaimView:
    return PendingFeatureViewClaimView(
        code_text=item.code,
        title=truncate(item.title, 80),
        partition=item.partition,
        contact_email=truncate(item.contact_email, 40),
        capacity=str(item.capacity),
        limit=str(item.limit),
        external_ref=item.external_ref,
        summary=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_pending_feature_view_claim_views(items: list[PendingFeatureViewClaim]) -> list[PendingFeatureViewClaimView]:
    views: list[PendingFeatureViewClaimView] = []
    for item in items:
        views.append(to_pending_feature_view_claim_view(item))
    return views


def sum_pending_feature_view_claim_view(view: PendingFeatureViewClaimView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_limit = int(view.limit)
    return float(parsed_capacity) + float(parsed_limit)


@dataclass
class PendingFeatureViewClaimWorkflow:
    """Moves pending feature view claims through their life cycle and keeps a journal of what it did."""

    store: PendingFeatureViewClaimStore
    validator: PendingFeatureViewClaimValidator
    clock: Clock
    journal: list[str]
    engine: PendingFeatureViewClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending feature view claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingFeatureViewClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending feature view claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingFeatureViewClaimStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending feature view claim {code} not found")
        result = self.engine.run(item)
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


def new_pending_feature_view_claim_workflow(
    store: PendingFeatureViewClaimStore,
    clock: Clock,
    flags: Registry,
) -> PendingFeatureViewClaimWorkflow:
    return PendingFeatureViewClaimWorkflow(
        store=store,
        validator=default_pending_feature_view_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_feature_view_claim_engine(flags),
    )


def pending_feature_view_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_feature_view_claim(score: float) -> str:
    """Names the band a pending feature view claim score falls in."""
    if score < 17.8:
        return "minimal"
    if score < 92.7:
        return "low"
    return "high"
