"""Scheduled connector claims: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledConnectorClaimStatus(StrEnum):
    """Where a scheduled connector claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledConnectorClaim:
    """The record of a scheduled connector claim and its current status."""

    code: str
    title: str
    phone: str
    archived: bool
    discount: float
    status: ScheduledConnectorClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledConnectorClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledConnectorClaimStatus) -> bool:
        match self.status:
            case ScheduledConnectorClaimStatus.PROPOSED:
                return next_ == ScheduledConnectorClaimStatus.REJECTED or next_ == ScheduledConnectorClaimStatus.WITHDRAWN
            case ScheduledConnectorClaimStatus.APPROVED:
                return next_ == ScheduledConnectorClaimStatus.REJECTED
            case ScheduledConnectorClaimStatus.REJECTED:
                return next_ == ScheduledConnectorClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledConnectorClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled connector claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> ScheduledConnectorClaim:
        return ScheduledConnectorClaim(
            code=self.code,
            title=self.title,
            phone=self.phone,
            archived=self.archived,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_connector_claim(code: str, title: str) -> ScheduledConnectorClaim:
    """Starts a scheduled connector claim in status proposed."""
    return ScheduledConnectorClaim(
        code=code,
        title=title,
        phone="",
        archived=False,
        discount=0.0,
        status=ScheduledConnectorClaimStatus.PROPOSED,
    )


class ScheduledConnectorClaimRule(Protocol):
    """A rule a scheduled connector claim must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledConnectorClaim) -> list[str]: ...


@dataclass
class ScheduledConnectorClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledConnectorClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class ScheduledConnectorClaimRequiredCodeRule:
    message: str

    def check(self, item: ScheduledConnectorClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledConnectorClaimPhoneLengthRule:
    max_length: int

    def check(self, item: ScheduledConnectorClaim) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledConnectorClaimValidator:
    """Runs every rule of a scheduled connector claim."""

    rules: list[ScheduledConnectorClaimRule]

    def validate(self, item: ScheduledConnectorClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledConnectorClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledConnectorClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_connector_claim_validator() -> ScheduledConnectorClaimValidator:
    return ScheduledConnectorClaimValidator(
        rules=[ScheduledConnectorClaimAllowedCodeRule(allowed=["fallback", "regional", "tiered"]), ScheduledConnectorClaimRequiredCodeRule(message="scheduled connector claim needs this field"), ScheduledConnectorClaimPhoneLengthRule(max_length=64)],
    )


class ScheduledConnectorClaimStore(Protocol):
    """Keeps scheduled connector claims by code."""

    def find(self, code: str) -> ScheduledConnectorClaim | None: ...

    def save(self, item: ScheduledConnectorClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledConnectorClaim]: ...


@dataclass
class MemoryScheduledConnectorClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledConnectorClaim]
    order: list[str]

    def find(self, code: str) -> ScheduledConnectorClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledConnectorClaim) -> None:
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

    def list(self) -> list[ScheduledConnectorClaim]:
        out: list[ScheduledConnectorClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_connector_claim_store() -> ScheduledConnectorClaimStore:
    return MemoryScheduledConnectorClaimStore(items={}, order=[])


@dataclass
class CachedScheduledConnectorClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledConnectorClaimStore
    entries: dict[str, ScheduledConnectorClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledConnectorClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledConnectorClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledConnectorClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledConnectorClaim]:
        return self.inner.list()


def new_cached_scheduled_connector_claim_store(
    inner: MemoryScheduledConnectorClaimStore,
    ttl: int,
    clock: Clock,
) -> ScheduledConnectorClaimStore:
    return CachedScheduledConnectorClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledConnectorClaimQuery:
    """Selects scheduled connector claims. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledConnectorClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledConnectorClaim]) -> list[ScheduledConnectorClaim]:
        matched: list[ScheduledConnectorClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_connector_claims(
    store: ScheduledConnectorClaimStore,
    query: ScheduledConnectorClaimQuery,
) -> list[ScheduledConnectorClaim]:
    return query.apply(store.list())


class ScheduledConnectorClaimStep(Protocol):
    """One step of the scheduled connector claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledConnectorClaim, value: float) -> float: ...


@dataclass
class CapScheduledConnectorClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledConnectorClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleScheduledConnectorClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledConnectorClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledConnectorClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledConnectorClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledConnectorClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledConnectorClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledConnectorClaimEngine:
    """Runs the scheduled connector claim steps in order and keeps a trace of each."""

    steps: list[ScheduledConnectorClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledConnectorClaim) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledConnectorClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_connector_claim_engine() -> ScheduledConnectorClaimEngine:
    return ScheduledConnectorClaimEngine(
        steps=[CapScheduledConnectorClaimAdjuster(cap=26714.0), TitleScheduledConnectorClaimAdjuster(factors={"online": 0.71, "central": 1.4, "east": 0.82}), PercentScheduledConnectorClaimAdjuster(percent=10.3), MinimumScheduledConnectorClaimAdjuster(minimum=19.4)],
        trace=[],
        floor=3.2,
        ceiling=20203.0,
    )


@dataclass
class ScheduledConnectorClaimView:
    """How screens and exports show a scheduled connector claim."""

    code: str
    title: str
    phone_text: str
    archived: str
    discount: str
    status_label: str


def to_scheduled_connector_claim_view(item: ScheduledConnectorClaim) -> ScheduledConnectorClaimView:
    return ScheduledConnectorClaimView(
        code=item.code,
        title=truncate(item.title, 40),
        phone_text=item.phone,
        archived=f"{item.archived}",
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_connector_claim_views(items: list[ScheduledConnectorClaim]) -> list[ScheduledConnectorClaimView]:
    views: list[ScheduledConnectorClaimView] = []
    for item in items:
        views.append(to_scheduled_connector_claim_view(item))
    return views


def sum_scheduled_connector_claim_view(view: ScheduledConnectorClaimView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


@dataclass
class ScheduledConnectorClaimService:
    """Moves scheduled connector claims through their life cycle and keeps a journal of what it did."""

    store: ScheduledConnectorClaimStore
    validator: ScheduledConnectorClaimValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledConnectorClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled connector claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledConnectorClaimStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled connector claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledConnectorClaimStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled connector claim {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_connector_claim_service(
    store: ScheduledConnectorClaimStore,
    clock: Clock,
) -> ScheduledConnectorClaimService:
    return ScheduledConnectorClaimService(
        store=store,
        validator=default_scheduled_connector_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_connector_claim_engine(),
    )


def normalize_scheduled_connector_claim_code(code: str) -> str:
    """Puts a scheduled connector claim code in its canonical SCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCC-"):
        return clean
    return f"SCC-{clean.replace(' ', '-')}"


def scheduled_connector_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_scheduled_connector_claim(score: float) -> str:
    """Names the band a scheduled connector claim score falls in."""
    if score < 48.0:
        return "medium"
    if score < 79.5:
        return "critical"
    if score < 88.3:
        return "ok"
    return "watch"


def probe_scheduled_connector_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-connector-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
