"""Pending incident digests: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.snapshot.primary_quarantine_proposal import (
    PrimaryQuarantineProposal,
    primary_quarantine_proposal_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingIncidentDigestStatus(StrEnum):
    """Where a pending incident digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingIncidentDigest:
    """One pending incident digest, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    starts_at: int
    rate: float
    updated_at: int
    capacity: int
    feature_name: str
    cost: float
    status: PendingIncidentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIncidentDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingIncidentDigestStatus) -> bool:
        match self.status:
            case PendingIncidentDigestStatus.DRAFT:
                return next_ == PendingIncidentDigestStatus.ACTIVE
            case PendingIncidentDigestStatus.PENDING:
                return next_ == PendingIncidentDigestStatus.ACTIVE or next_ == PendingIncidentDigestStatus.CLOSED
            case PendingIncidentDigestStatus.ACTIVE:
                match next_:
                    case PendingIncidentDigestStatus.SUSPENDED:
                        return True
                return False
            case PendingIncidentDigestStatus.SUSPENDED:
                return next_ == PendingIncidentDigestStatus.CLOSED
        return False

    def move_to(self, next_: PendingIncidentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending incident digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.updated_at) - self.cost, 2)

    def copy(self) -> PendingIncidentDigest:
        return PendingIncidentDigest(
            code=self.code,
            title=self.title,
            unit=self.unit,
            starts_at=self.starts_at,
            rate=self.rate,
            updated_at=self.updated_at,
            capacity=self.capacity,
            feature_name=self.feature_name,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_incident_digest(code: str, title: str) -> PendingIncidentDigest:
    """Starts a pending incident digest in status draft."""
    return PendingIncidentDigest(
        code=code,
        title=title,
        unit="",
        starts_at=0,
        rate=0.0,
        updated_at=0,
        capacity=0,
        feature_name="",
        cost=0.0,
        status=PendingIncidentDigestStatus.DRAFT,
    )


class PendingIncidentDigestRule(Protocol):
    """A rule a pending incident digest must pass. Check returns its problems, or none."""

    def check(self, item: PendingIncidentDigest) -> list[str]: ...


@dataclass
class PendingIncidentDigestRequiredTitleRule:
    message: str

    def check(self, item: PendingIncidentDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentDigestCodePrefixRule:
    prefix: str

    def check(self, item: PendingIncidentDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingIncidentDigestTitleLengthRule:
    max_length: int

    def check(self, item: PendingIncidentDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIncidentDigestValidator:
    """Runs every rule of a pending incident digest."""

    rules: list[PendingIncidentDigestRule]

    def validate(self, item: PendingIncidentDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingIncidentDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingIncidentDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_incident_digest_validator() -> PendingIncidentDigestValidator:
    return PendingIncidentDigestValidator(
        rules=[PendingIncidentDigestRequiredTitleRule(message="pending incident digest needs this field"), PendingIncidentDigestCodePrefixRule(prefix="ACM"), PendingIncidentDigestTitleLengthRule(max_length=1000)],
    )


class PendingIncidentDigestStore(Protocol):
    """Keeps pending incident digests by code."""

    def find(self, code: str) -> PendingIncidentDigest | None: ...

    def save(self, item: PendingIncidentDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingIncidentDigest]: ...


@dataclass
class MemoryPendingIncidentDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingIncidentDigest]
    order: list[str]

    def find(self, code: str) -> PendingIncidentDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingIncidentDigest) -> None:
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

    def list(self) -> list[PendingIncidentDigest]:
        out: list[PendingIncidentDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_incident_digest_store() -> PendingIncidentDigestStore:
    return MemoryPendingIncidentDigestStore(items={}, order=[])


@dataclass
class CachedPendingIncidentDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingIncidentDigestStore
    entries: dict[str, PendingIncidentDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingIncidentDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingIncidentDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingIncidentDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingIncidentDigest]:
        return self.inner.list()


def new_cached_pending_incident_digest_store(
    inner: MemoryPendingIncidentDigestStore,
    ttl: int,
    clock: Clock,
) -> PendingIncidentDigestStore:
    return CachedPendingIncidentDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingIncidentDigestQuery:
    """Selects pending incident digests. Empty fields match all."""

    unit: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingIncidentDigest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingIncidentDigest]) -> list[PendingIncidentDigest]:
        matched: list[PendingIncidentDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_incident_digests(
    store: PendingIncidentDigestStore,
    query: PendingIncidentDigestQuery,
) -> list[PendingIncidentDigest]:
    return query.apply(store.list())


class PendingIncidentDigestAdjuster(Protocol):
    """One step of the pending incident digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingIncidentDigest, value: float) -> float: ...


@dataclass
class TieredPendingIncidentDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingIncidentDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingIncidentDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingIncidentDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPendingIncidentDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingIncidentDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingIncidentDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingIncidentDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingIncidentDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingIncidentDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitPendingIncidentDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PendingIncidentDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingIncidentDigestEngine:
    """Runs the pending incident digest steps in order and keeps a trace of each."""

    steps: list[PendingIncidentDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingIncidentDigest) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[PendingIncidentDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_incident_digest_engine() -> PendingIncidentDigestEngine:
    return PendingIncidentDigestEngine(
        steps=[TieredPendingIncidentDigestAdjuster(bounds=[6443.0, 6578.0, 7522.0, 7836.0], rates=[0.88, 0.93, 0.9, 0.92]), MinimumPendingIncidentDigestAdjuster(minimum=48.1), PercentPendingIncidentDigestAdjuster(percent=21.2), RoundingPendingIncidentDigestAdjuster(step=0.25), CapPendingIncidentDigestAdjuster(cap=46435.0), UnitPendingIncidentDigestAdjuster(factors={"west": 0.85, "retail": 1.03, "online": 1.19})],
        trace=[],
        floor=4.7,
        ceiling=35870.1,
    )


@dataclass
class PendingIncidentDigestView:
    """How screens and exports show a pending incident digest."""

    code: str
    title: str
    unit: str
    starts_at: str
    rate: str
    updated_at: str
    capacity_text: str
    feature_name_text: str
    cost_text: str
    status_label: str


def to_pending_incident_digest_view(item: PendingIncidentDigest) -> PendingIncidentDigestView:
    return PendingIncidentDigestView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 120),
        unit=item.unit,
        starts_at=str(item.starts_at),
        rate=format(item.rate, ".2f"),
        updated_at=str(item.updated_at),
        capacity_text=str(item.capacity),
        feature_name_text=item.feature_name,
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_incident_digest_views(items: list[PendingIncidentDigest]) -> list[PendingIncidentDigestView]:
    views: list[PendingIncidentDigestView] = []
    for item in items:
        views.append(to_pending_incident_digest_view(item))
    return views


def sum_pending_incident_digest_view(view: PendingIncidentDigestView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_rate = float(view.rate)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_starts_at) + parsed_rate + float(parsed_updated_at)


@dataclass
class PendingIncidentDigestReport:
    """Totals of pending incident digests by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_pending_incident_digest_report(
    title: str,
    items: list[PendingIncidentDigest],
    clock: Clock,
) -> PendingIncidentDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return PendingIncidentDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingIncidentDigestWorkflow:
    """Moves pending incident digests through their life cycle and keeps a journal of what it did."""

    store: PendingIncidentDigestStore
    validator: PendingIncidentDigestValidator
    clock: Clock
    journal: list[str]
    engine: PendingIncidentDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingIncidentDigestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingIncidentDigestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident digest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_incident_digest_workflow(
    store: PendingIncidentDigestStore,
    clock: Clock,
) -> PendingIncidentDigestWorkflow:
    return PendingIncidentDigestWorkflow(
        store=store,
        validator=default_pending_incident_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_incident_digest_engine(),
    )


def pending_incident_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_incident_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_pending_incident_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-incident-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_quarantine_proposals_for_digest(items: list[PrimaryQuarantineProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_incident_digests_from_proposal(
    items: list[PrimaryQuarantineProposal],
) -> list[PendingIncidentDigest]:
    out: list[PendingIncidentDigest] = []
    for item in items:
        derived = new_pending_incident_digest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_pending_incident_digest(item: PendingIncidentDigest) -> str:
    return primary_quarantine_proposal_bucket(item.effective_volume())
