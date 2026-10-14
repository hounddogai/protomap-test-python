"""Sync run estimates: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SyncRunEstimateStatus(StrEnum):
    """Where a sync run estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SyncRunEstimate:
    """A sync run estimate. Its code is unique within a tenant."""

    code: str
    label: str
    threshold: float
    window_days: int
    job_id: str
    source: str
    segment: str
    discount: float
    channel: str
    owner_id: str
    status: SyncRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SyncRunEstimateStatus) -> bool:
        match self.status:
            case SyncRunEstimateStatus.PLANNED:
                return next_ == SyncRunEstimateStatus.COMPLETED or next_ == SyncRunEstimateStatus.CANCELLED
            case SyncRunEstimateStatus.SCHEDULED:
                return next_ == SyncRunEstimateStatus.IN_PROGRESS or next_ == SyncRunEstimateStatus.CANCELLED
            case SyncRunEstimateStatus.IN_PROGRESS:
                match next_:
                    case SyncRunEstimateStatus.COMPLETED:
                        return True
                return False
            case SyncRunEstimateStatus.COMPLETED:
                return next_ == SyncRunEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: SyncRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(self.threshold + self.discount, 2)

    def copy(self) -> SyncRunEstimate:
        return SyncRunEstimate(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            window_days=self.window_days,
            job_id=self.job_id,
            source=self.source,
            segment=self.segment,
            discount=self.discount,
            channel=self.channel,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_sync_run_estimate(code: str, label: str) -> SyncRunEstimate:
    """Starts a sync run estimate in status planned."""
    return SyncRunEstimate(
        code=code,
        label=label,
        threshold=0.0,
        window_days=0,
        job_id="",
        source="",
        segment="",
        discount=0.0,
        channel="",
        owner_id="",
        status=SyncRunEstimateStatus.PLANNED,
    )


class SyncRunEstimateRule(Protocol):
    """A rule a sync run estimate must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunEstimate) -> list[str]: ...


@dataclass
class SyncRunEstimateCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunEstimateJobIdLengthRule:
    max_length: int

    def check(self, item: SyncRunEstimate) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunEstimateRequiredCodeRule:
    message: str

    def check(self, item: SyncRunEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunEstimateAllowedSourceRule:
    allowed: list[str]

    def check(self, item: SyncRunEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is stale"]
        return []


@dataclass
class SyncRunEstimateSourceLengthRule:
    max_length: int

    def check(self, item: SyncRunEstimate) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunEstimateValidator:
    """Runs every rule of a sync run estimate."""

    rules: list[SyncRunEstimateRule]

    def validate(self, item: SyncRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_estimate_validator() -> SyncRunEstimateValidator:
    return SyncRunEstimateValidator(
        rules=[SyncRunEstimateCodePrefixRule(prefix="REF"), SyncRunEstimateJobIdLengthRule(max_length=16), SyncRunEstimateRequiredCodeRule(message="sync run estimate needs this field"), SyncRunEstimateAllowedSourceRule(allowed=["pending", "pending"]), SyncRunEstimateSourceLengthRule(max_length=1000)],
    )


class SyncRunEstimateStore(Protocol):
    """Keeps sync run estimates by code."""

    def find(self, code: str) -> SyncRunEstimate | None: ...

    def save(self, item: SyncRunEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunEstimate]: ...


@dataclass
class MemorySyncRunEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunEstimate]
    order: list[str]

    def find(self, code: str) -> SyncRunEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunEstimate) -> None:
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

    def list(self) -> list[SyncRunEstimate]:
        out: list[SyncRunEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_estimate_store() -> SyncRunEstimateStore:
    return MemorySyncRunEstimateStore(items={}, order=[])


@dataclass
class CachedSyncRunEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunEstimateStore
    entries: dict[str, SyncRunEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunEstimate]:
        return self.inner.list()


def new_cached_sync_run_estimate_store(
    inner: MemorySyncRunEstimateStore,
    ttl: int,
    clock: Clock,
) -> SyncRunEstimateStore:
    return CachedSyncRunEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunEstimateQuery:
    """Selects sync run estimates. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunEstimate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunEstimate]) -> list[SyncRunEstimate]:
        matched: list[SyncRunEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_estimates(store: SyncRunEstimateStore, query: SyncRunEstimateQuery) -> list[SyncRunEstimate]:
    return query.apply(store.list())


class SyncRunEstimateAdjuster(Protocol):
    """One step of the sync run estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunEstimate, value: float) -> float: ...


@dataclass
class CapSyncRunEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSyncRunEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunEstimateWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: SyncRunEstimate, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class MinimumSyncRunEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSyncRunEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSyncRunEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SyncRunEstimateEngine:
    """Runs the sync run estimate steps in order and keeps a trace of each."""

    steps: list[SyncRunEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunEstimate) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[SyncRunEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_estimate_engine(flags: Registry) -> SyncRunEstimateEngine:
    return SyncRunEstimateEngine(
        steps=[CapSyncRunEstimateAdjuster(cap=40740.0), FlaggedSyncRunEstimateAdjuster(flags=flags, flag="sync-run-estimate-global", percent=5.4), SyncRunEstimateWindowDaysOffsetAdjuster(weight=0.97), MinimumSyncRunEstimateAdjuster(minimum=22.9), PercentSyncRunEstimateAdjuster(percent=14.5), TieredSyncRunEstimateAdjuster(bounds=[1504.0, 1805.0, 9007.0], rates=[0.92, 1.09, 0.84])],
        trace=[],
        floor=1.9,
        ceiling=58437.4,
    )


def probe_sync_run_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_sync_run_estimate_code(code: str) -> str:
    """Puts a sync run estimate code in its canonical SRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRE-"):
        return clean
    return f"SRE-{clean.replace(' ', '-')}"


def sync_run_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
