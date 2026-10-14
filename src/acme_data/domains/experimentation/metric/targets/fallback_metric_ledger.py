"""Fallback metric ledgers: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.slot.exposure_bundle import ExposureBundle
from acme_data.domains.experimentation.exposure.slot.exposure_slot import normalize_exposure_slot_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackMetricLedgerStatus(StrEnum):
    """Where a fallback metric ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackMetricLedger:
    """A fallback metric ledger as the metric team keeps it."""

    code: str
    title: str
    job_id: str
    bytes_scanned: int
    rate: float
    status: FallbackMetricLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMetricLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackMetricLedgerStatus) -> bool:
        match self.status:
            case FallbackMetricLedgerStatus.CREATED:
                match next_:
                    case FallbackMetricLedgerStatus.PUBLISHED | FallbackMetricLedgerStatus.RETIRED:
                        return True
                return False
            case FallbackMetricLedgerStatus.VALIDATED:
                match next_:
                    case FallbackMetricLedgerStatus.PUBLISHED | FallbackMetricLedgerStatus.RETIRED:
                        return True
                return False
            case FallbackMetricLedgerStatus.PUBLISHED:
                return next_ == FallbackMetricLedgerStatus.RETIRED
        return False

    def move_to(self, next_: FallbackMetricLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback metric ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(self.rate - float(self.bytes_scanned), 2)

    def copy(self) -> FallbackMetricLedger:
        return FallbackMetricLedger(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_metric_ledger(code: str, title: str) -> FallbackMetricLedger:
    """Starts a fallback metric ledger in status created."""
    return FallbackMetricLedger(
        code=code,
        title=title,
        job_id="",
        bytes_scanned=0,
        rate=0.0,
        status=FallbackMetricLedgerStatus.CREATED,
    )


class FallbackMetricLedgerRule(Protocol):
    """A rule a fallback metric ledger must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMetricLedger) -> list[str]: ...


@dataclass
class FallbackMetricLedgerTitleLengthRule:
    max_length: int

    def check(self, item: FallbackMetricLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMetricLedgerRequiredJobIdRule:
    message: str

    def check(self, item: FallbackMetricLedger) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMetricLedgerJobIdLengthRule:
    max_length: int

    def check(self, item: FallbackMetricLedger) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMetricLedgerRequiredTitleRule:
    message: str

    def check(self, item: FallbackMetricLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMetricLedgerValidator:
    """Runs every rule of a fallback metric ledger."""

    rules: list[FallbackMetricLedgerRule]

    def validate(self, item: FallbackMetricLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackMetricLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMetricLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_metric_ledger_validator() -> FallbackMetricLedgerValidator:
    return FallbackMetricLedgerValidator(
        rules=[FallbackMetricLedgerTitleLengthRule(max_length=64), FallbackMetricLedgerRequiredJobIdRule(message="fallback metric ledger needs this field"), FallbackMetricLedgerJobIdLengthRule(max_length=32), FallbackMetricLedgerRequiredTitleRule(message="fallback metric ledger needs this field")],
    )


class FallbackMetricLedgerStore(Protocol):
    """Keeps fallback metric ledgers by code."""

    def find(self, code: str) -> FallbackMetricLedger | None: ...

    def save(self, item: FallbackMetricLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMetricLedger]: ...


@dataclass
class MemoryFallbackMetricLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMetricLedger]
    order: list[str]

    def find(self, code: str) -> FallbackMetricLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMetricLedger) -> None:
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

    def list(self) -> list[FallbackMetricLedger]:
        out: list[FallbackMetricLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_metric_ledger_store() -> FallbackMetricLedgerStore:
    return MemoryFallbackMetricLedgerStore(items={}, order=[])


@dataclass
class CachedFallbackMetricLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMetricLedgerStore
    entries: dict[str, FallbackMetricLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMetricLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMetricLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMetricLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMetricLedger]:
        return self.inner.list()


def new_cached_fallback_metric_ledger_store(
    inner: MemoryFallbackMetricLedgerStore,
    ttl: int,
    clock: Clock,
) -> FallbackMetricLedgerStore:
    return CachedFallbackMetricLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMetricLedgerQuery:
    """Selects fallback metric ledgers. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMetricLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMetricLedger]) -> list[FallbackMetricLedger]:
        matched: list[FallbackMetricLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_metric_ledgers(
    store: FallbackMetricLedgerStore,
    query: FallbackMetricLedgerQuery,
) -> list[FallbackMetricLedger]:
    return query.apply(store.list())


class FallbackMetricLedgerStep(Protocol):
    """One step of the fallback metric ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMetricLedger, value: float) -> float: ...


@dataclass
class CapFallbackMetricLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackMetricLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackMetricLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMetricLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackMetricLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackMetricLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackMetricLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackMetricLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackMetricLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackMetricLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingFallbackMetricLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackMetricLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackMetricLedgerEngine:
    """Runs the fallback metric ledger steps in order and keeps a trace of each."""

    steps: list[FallbackMetricLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackMetricLedger) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackMetricLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_metric_ledger_engine(flags: Registry) -> FallbackMetricLedgerEngine:
    return FallbackMetricLedgerEngine(
        steps=[CapFallbackMetricLedgerAdjuster(cap=35274.0), PercentFallbackMetricLedgerAdjuster(percent=-4.4), TieredFallbackMetricLedgerAdjuster(bounds=[6981.0, 7881.0], rates=[0.96, 1.09]), FlaggedFallbackMetricLedgerAdjuster(flags=flags, flag="fallback-metric-ledger-strict", percent=-3.5), MinimumFallbackMetricLedgerAdjuster(minimum=37.4), RoundingFallbackMetricLedgerAdjuster(step=5.0)],
        trace=[],
        floor=4.9,
        ceiling=19654.5,
    )


def probe_fallback_metric_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-metric-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_metric_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_fallback_metric_ledger_code(code: str) -> str:
    """Puts a fallback metric ledger code in its canonical FML- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FML-"):
        return clean
    return f"FML-{clean.replace(' ', '-')}"


def merge_fallback_metric_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_exposure_bundles_for_ledger(items: list[ExposureBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_fallback_metric_ledgers_from_bundle(items: list[ExposureBundle]) -> list[FallbackMetricLedger]:
    out: list[FallbackMetricLedger] = []
    for item in items:
        derived = new_fallback_metric_ledger(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_fallback_metric_ledger(item: FallbackMetricLedger) -> str:
    return normalize_exposure_slot_code(item.code)
