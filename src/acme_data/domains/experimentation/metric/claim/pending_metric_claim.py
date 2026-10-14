"""Pending metric claims: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingMetricClaimStatus(StrEnum):
    """Where a pending metric claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingMetricClaim:
    """A pending metric claim. Its code is unique within a tenant."""

    code: str
    title: str
    budget: float
    revision: int
    watermark: int
    expires_at: int
    channel: str
    status: PendingMetricClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMetricClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingMetricClaimStatus) -> bool:
        match self.status:
            case PendingMetricClaimStatus.IDLE:
                match next_:
                    case PendingMetricClaimStatus.WARMING | PendingMetricClaimStatus.DRAINING:
                        return True
                return False
            case PendingMetricClaimStatus.WARMING:
                return next_ == PendingMetricClaimStatus.STOPPED
            case PendingMetricClaimStatus.READY:
                return next_ == PendingMetricClaimStatus.STOPPED
            case PendingMetricClaimStatus.DRAINING:
                match next_:
                    case PendingMetricClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingMetricClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending metric claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'pending metric claim'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.expires_at) + self.budget, 2)

    def copy(self) -> PendingMetricClaim:
        return PendingMetricClaim(
            code=self.code,
            title=self.title,
            budget=self.budget,
            revision=self.revision,
            watermark=self.watermark,
            expires_at=self.expires_at,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_metric_claim(code: str, title: str) -> PendingMetricClaim:
    """Starts a pending metric claim in status idle."""
    return PendingMetricClaim(
        code=code,
        title=title,
        budget=0.0,
        revision=0,
        watermark=0,
        expires_at=0,
        channel="",
        status=PendingMetricClaimStatus.IDLE,
    )


class PendingMetricClaimRule(Protocol):
    """A rule a pending metric claim must pass. Check returns its problems, or none."""

    def check(self, item: PendingMetricClaim) -> list[str]: ...


@dataclass
class PendingMetricClaimWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PendingMetricClaim) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class PendingMetricClaimChannelLengthRule:
    max_length: int

    def check(self, item: PendingMetricClaim) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMetricClaimExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingMetricClaim) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class PendingMetricClaimValidator:
    """Runs every rule of a pending metric claim."""

    rules: list[PendingMetricClaimRule]

    def validate(self, item: PendingMetricClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingMetricClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMetricClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_metric_claim_validator() -> PendingMetricClaimValidator:
    return PendingMetricClaimValidator(
        rules=[PendingMetricClaimWatermarkRangeRule(min=80, max=120), PendingMetricClaimChannelLengthRule(max_length=16), PendingMetricClaimExpiresAtRangeRule(min=64, max=1000)],
    )


class PendingMetricClaimStore(Protocol):
    """Keeps pending metric claims by code."""

    def find(self, code: str) -> PendingMetricClaim | None: ...

    def save(self, item: PendingMetricClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMetricClaim]: ...


@dataclass
class MemoryPendingMetricClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMetricClaim]
    order: list[str]

    def find(self, code: str) -> PendingMetricClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMetricClaim) -> None:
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

    def list(self) -> list[PendingMetricClaim]:
        out: list[PendingMetricClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_metric_claim_store() -> PendingMetricClaimStore:
    return MemoryPendingMetricClaimStore(items={}, order=[])


@dataclass
class CachedPendingMetricClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMetricClaimStore
    entries: dict[str, PendingMetricClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMetricClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMetricClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMetricClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMetricClaim]:
        return self.inner.list()


def new_cached_pending_metric_claim_store(
    inner: MemoryPendingMetricClaimStore,
    ttl: int,
    clock: Clock,
) -> PendingMetricClaimStore:
    return CachedPendingMetricClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMetricClaimQuery:
    """Selects pending metric claims. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMetricClaim) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMetricClaim]) -> list[PendingMetricClaim]:
        matched: list[PendingMetricClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_metric_claims(
    store: PendingMetricClaimStore,
    query: PendingMetricClaimQuery,
) -> list[PendingMetricClaim]:
    return query.apply(store.list())


class PendingMetricClaimModifier(Protocol):
    """One step of the pending metric claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingMetricClaim, value: float) -> float: ...


@dataclass
class CapPendingMetricClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingMetricClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelPendingMetricClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PendingMetricClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingMetricClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingMetricClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingMetricClaimWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: PendingMetricClaim, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentPendingMetricClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingMetricClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingMetricClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingMetricClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingMetricClaimEngine:
    """Runs the pending metric claim steps in order and keeps a trace of each."""

    steps: list[PendingMetricClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingMetricClaim) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[PendingMetricClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_metric_claim_engine() -> PendingMetricClaimEngine:
    return PendingMetricClaimEngine(
        steps=[CapPendingMetricClaimAdjuster(cap=4232.0), ChannelPendingMetricClaimAdjuster(factors={"east": 1.2, "retail": 0.87}), RoundingPendingMetricClaimAdjuster(step=0.5), PendingMetricClaimWatermarkOffsetAdjuster(weight=1.22), PercentPendingMetricClaimAdjuster(percent=7.0), TieredPendingMetricClaimAdjuster(bounds=[8373.0, 9534.0], rates=[1.06, 0.81])],
        trace=[],
        floor=1.5,
        ceiling=93934.4,
    )


@dataclass
class PendingMetricClaimReport:
    """Totals of pending metric claims by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_pending_metric_claim_report(
    title: str,
    items: list[PendingMetricClaim],
    clock: Clock,
) -> PendingMetricClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingMetricClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_metric_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-metric-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_metric_claim_code(code: str) -> str:
    """Puts a pending metric claim code in its canonical PMC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMC-"):
        return clean
    return f"PMC-{clean.replace(' ', '-')}"


def pending_metric_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
