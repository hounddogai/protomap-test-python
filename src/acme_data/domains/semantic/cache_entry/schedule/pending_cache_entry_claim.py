"""Pending cache entry claims: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingCacheEntryClaimStatus(StrEnum):
    """Where a pending cache entry claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingCacheEntryClaim:
    """One pending cache entry claim, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    capacity: int
    segment: str
    expires_at: int
    floor_value: float
    rate: float
    feature_name: str
    status: PendingCacheEntryClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCacheEntryClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingCacheEntryClaimStatus) -> bool:
        match self.status:
            case PendingCacheEntryClaimStatus.IDLE:
                match next_:
                    case PendingCacheEntryClaimStatus.WARMING | PendingCacheEntryClaimStatus.READY:
                        return True
                return False
            case PendingCacheEntryClaimStatus.WARMING:
                return next_ == PendingCacheEntryClaimStatus.STOPPED
            case PendingCacheEntryClaimStatus.READY:
                match next_:
                    case PendingCacheEntryClaimStatus.DRAINING:
                        return True
                return False
            case PendingCacheEntryClaimStatus.DRAINING:
                return next_ == PendingCacheEntryClaimStatus.STOPPED
        return False

    def move_to(self, next_: PendingCacheEntryClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cache entry claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(self.floor_value + float(self.expires_at), 2)

    def copy(self) -> PendingCacheEntryClaim:
        return PendingCacheEntryClaim(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            capacity=self.capacity,
            segment=self.segment,
            expires_at=self.expires_at,
            floor_value=self.floor_value,
            rate=self.rate,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_cache_entry_claim(code: str, label: str) -> PendingCacheEntryClaim:
    """Starts a pending cache entry claim in status idle."""
    return PendingCacheEntryClaim(
        code=code,
        label=label,
        reviewer="",
        capacity=0,
        segment="",
        expires_at=0,
        floor_value=0.0,
        rate=0.0,
        feature_name="",
        status=PendingCacheEntryClaimStatus.IDLE,
    )


class PendingCacheEntryClaimRule(Protocol):
    """A rule a pending cache entry claim must pass. Check returns its problems, or none."""

    def check(self, item: PendingCacheEntryClaim) -> list[str]: ...


@dataclass
class PendingCacheEntryClaimCodeLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntryClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntryClaimRequiredCodeRule:
    message: str

    def check(self, item: PendingCacheEntryClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntryClaimRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingCacheEntryClaim) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCacheEntryClaimValidator:
    """Runs every rule of a pending cache entry claim."""

    rules: list[PendingCacheEntryClaimRule]

    def validate(self, item: PendingCacheEntryClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingCacheEntryClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCacheEntryClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cache_entry_claim_validator() -> PendingCacheEntryClaimValidator:
    return PendingCacheEntryClaimValidator(
        rules=[PendingCacheEntryClaimCodeLengthRule(max_length=1000), PendingCacheEntryClaimRequiredCodeRule(message="pending cache entry claim needs a value"), PendingCacheEntryClaimRateRangeRule(min=6.9, max=4052.6)],
    )


class PendingCacheEntryClaimStore(Protocol):
    """Keeps pending cache entry claims by code."""

    def find(self, code: str) -> PendingCacheEntryClaim | None: ...

    def save(self, item: PendingCacheEntryClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCacheEntryClaim]: ...


@dataclass
class MemoryPendingCacheEntryClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCacheEntryClaim]
    order: list[str]

    def find(self, code: str) -> PendingCacheEntryClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCacheEntryClaim) -> None:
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

    def list(self) -> list[PendingCacheEntryClaim]:
        out: list[PendingCacheEntryClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cache_entry_claim_store() -> PendingCacheEntryClaimStore:
    return MemoryPendingCacheEntryClaimStore(items={}, order=[])


@dataclass
class CachedPendingCacheEntryClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCacheEntryClaimStore
    entries: dict[str, PendingCacheEntryClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCacheEntryClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCacheEntryClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCacheEntryClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCacheEntryClaim]:
        return self.inner.list()


def new_cached_pending_cache_entry_claim_store(
    inner: MemoryPendingCacheEntryClaimStore,
    ttl: int,
    clock: Clock,
) -> PendingCacheEntryClaimStore:
    return CachedPendingCacheEntryClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCacheEntryClaimQuery:
    """Selects pending cache entry claims. Empty fields match all."""

    segment: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCacheEntryClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCacheEntryClaim]) -> list[PendingCacheEntryClaim]:
        matched: list[PendingCacheEntryClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cache_entry_claims(
    store: PendingCacheEntryClaimStore,
    query: PendingCacheEntryClaimQuery,
) -> list[PendingCacheEntryClaim]:
    return query.apply(store.list())


class PendingCacheEntryClaimAdjuster(Protocol):
    """One step of the pending cache entry claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCacheEntryClaim, value: float) -> float: ...


@dataclass
class MinimumPendingCacheEntryClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingCacheEntryClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPendingCacheEntryClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingCacheEntryClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPendingCacheEntryClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCacheEntryClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingCacheEntryClaimExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: PendingCacheEntryClaim, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedPendingCacheEntryClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingCacheEntryClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingCacheEntryClaimEngine:
    """Runs the pending cache entry claim steps in order and keeps a trace of each."""

    steps: list[PendingCacheEntryClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingCacheEntryClaim) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingCacheEntryClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_cache_entry_claim_engine(flags: Registry) -> PendingCacheEntryClaimEngine:
    return PendingCacheEntryClaimEngine(
        steps=[MinimumPendingCacheEntryClaimAdjuster(minimum=6.8), RoundingPendingCacheEntryClaimAdjuster(step=0.1), TieredPendingCacheEntryClaimAdjuster(bounds=[2820.0, 9103.0], rates=[1.16, 1.17]), PendingCacheEntryClaimExpiresAtOffsetAdjuster(weight=1.68), FlaggedPendingCacheEntryClaimAdjuster(flags=flags, flag="pending-cache-entry-claim-default", percent=8.9)],
        trace=[],
        floor=3.9,
        ceiling=76494.6,
    )


@dataclass
class PendingCacheEntryClaimView:
    """How screens and exports show a pending cache entry claim."""

    code: str
    label_text: str
    reviewer: str
    capacity: str
    segment: str
    expires_at: str
    floor_value: str
    rate: str
    feature_name: str
    status_label: str


def to_pending_cache_entry_claim_view(item: PendingCacheEntryClaim) -> PendingCacheEntryClaimView:
    return PendingCacheEntryClaimView(
        code=item.code,
        label_text=truncate(item.label, 80),
        reviewer=truncate(item.reviewer, 64),
        capacity=str(item.capacity),
        segment=truncate(item.segment, 40),
        expires_at=str(item.expires_at),
        floor_value=format(item.floor_value, ".2f"),
        rate=format(item.rate, ".2f"),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_pending_cache_entry_claim_views(items: list[PendingCacheEntryClaim]) -> list[PendingCacheEntryClaimView]:
    views: list[PendingCacheEntryClaimView] = []
    for item in items:
        views.append(to_pending_cache_entry_claim_view(item))
    return views


def sum_pending_cache_entry_claim_view(view: PendingCacheEntryClaimView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_expires_at = int(view.expires_at)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_capacity) + float(parsed_expires_at) + parsed_floor_value


@dataclass
class PendingCacheEntryClaimReport:
    """Totals of pending cache entry claims by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_pending_cache_entry_claim_report(
    title: str,
    items: list[PendingCacheEntryClaim],
    clock: Clock,
) -> PendingCacheEntryClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingCacheEntryClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingCacheEntryClaimDesk:
    """Moves pending cache entry claims through their life cycle and keeps a journal of what it did."""

    store: PendingCacheEntryClaimStore
    validator: PendingCacheEntryClaimValidator
    clock: Clock
    journal: list[str]
    engine: PendingCacheEntryClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCacheEntryClaimStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCacheEntryClaimStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry claim {code} not found")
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


def new_pending_cache_entry_claim_desk(
    store: PendingCacheEntryClaimStore,
    clock: Clock,
    flags: Registry,
) -> PendingCacheEntryClaimDesk:
    return PendingCacheEntryClaimDesk(
        store=store,
        validator=default_pending_cache_entry_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_cache_entry_claim_engine(flags),
    )


def classify_pending_cache_entry_claim(score: float) -> str:
    """Names the band a pending cache entry claim score falls in."""
    if score < 18.9:
        return "elevated"
    if score < 34.9:
        return "low"
    if score < 36.2:
        return "minimal"
    if score < 56.5:
        return "medium"
    return "high"


def normalize_pending_cache_entry_claim_code(code: str) -> str:
    """Puts a pending cache entry claim code in its canonical PCEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCEC-"):
        return clean
    return f"PCEC-{clean.replace(' ', '-')}"


def pending_cache_entry_claim_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
