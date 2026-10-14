"""Check run estimates: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.mapping.profile_mapping import ProfileMapping
from acme_data.domains.quality.profile.mapping.profile_threshold import normalize_profile_threshold_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CheckRunEstimateStatus(StrEnum):
    """Where a check run estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CheckRunEstimate:
    """One check run estimate, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    timezone: str
    rate: float
    partition: str
    row_count: int
    ceiling: float
    status: CheckRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CheckRunEstimateStatus) -> bool:
        match self.status:
            case CheckRunEstimateStatus.NEW:
                return next_ == CheckRunEstimateStatus.QUEUED or next_ == CheckRunEstimateStatus.FAILED
            case CheckRunEstimateStatus.QUEUED:
                return next_ == CheckRunEstimateStatus.FAILED
            case CheckRunEstimateStatus.RUNNING:
                return next_ == CheckRunEstimateStatus.FAILED
            case CheckRunEstimateStatus.DONE:
                return next_ == CheckRunEstimateStatus.FAILED
        return False

    def move_to(self, next_: CheckRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(self.rate - float(self.row_count), 2)

    def copy(self) -> CheckRunEstimate:
        return CheckRunEstimate(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            timezone=self.timezone,
            rate=self.rate,
            partition=self.partition,
            row_count=self.row_count,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_check_run_estimate(code: str, label: str) -> CheckRunEstimate:
    """Starts a check run estimate in status new."""
    return CheckRunEstimate(
        code=code,
        label=label,
        grace_days=0,
        timezone="",
        rate=0.0,
        partition="",
        row_count=0,
        ceiling=0.0,
        status=CheckRunEstimateStatus.NEW,
    )


class CheckRunEstimateStore(Protocol):
    """Keeps check run estimates by code."""

    def find(self, code: str) -> CheckRunEstimate | None: ...

    def save(self, item: CheckRunEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunEstimate]: ...


@dataclass
class MemoryCheckRunEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunEstimate]
    order: list[str]

    def find(self, code: str) -> CheckRunEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunEstimate) -> None:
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

    def list(self) -> list[CheckRunEstimate]:
        out: list[CheckRunEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_estimate_store() -> CheckRunEstimateStore:
    return MemoryCheckRunEstimateStore(items={}, order=[])


@dataclass
class CachedCheckRunEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunEstimateStore
    entries: dict[str, CheckRunEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunEstimate]:
        return self.inner.list()


def new_cached_check_run_estimate_store(
    inner: MemoryCheckRunEstimateStore,
    ttl: int,
    clock: Clock,
) -> CheckRunEstimateStore:
    return CachedCheckRunEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunEstimateQuery:
    """Selects check run estimates. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunEstimate]) -> list[CheckRunEstimate]:
        matched: list[CheckRunEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_estimates(store: CheckRunEstimateStore, query: CheckRunEstimateQuery) -> list[CheckRunEstimate]:
    return query.apply(store.list())


class CheckRunEstimateModifier(Protocol):
    """One step of the check run estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunEstimate, value: float) -> float: ...


@dataclass
class LabelCheckRunEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CheckRunEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCheckRunEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCheckRunEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCheckRunEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CheckRunEstimateCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: CheckRunEstimate, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class FlaggedCheckRunEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunEstimateEngine:
    """Runs the check run estimate steps in order and keeps a trace of each."""

    steps: list[CheckRunEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunEstimate) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[CheckRunEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_estimate_engine(flags: Registry) -> CheckRunEstimateEngine:
    return CheckRunEstimateEngine(
        steps=[LabelCheckRunEstimateAdjuster(factors={"west": 1.2}), TieredCheckRunEstimateAdjuster(bounds=[2035.0, 4984.0, 7458.0, 9947.0], rates=[1.14, 0.84, 1.13, 0.95]), CapCheckRunEstimateAdjuster(cap=44258.0), RoundingCheckRunEstimateAdjuster(step=0.5), CheckRunEstimateCeilingOffsetAdjuster(weight=1.41), FlaggedCheckRunEstimateAdjuster(flags=flags, flag="check-run-estimate-adaptive", percent=2.7)],
        trace=[],
        floor=0.6,
        ceiling=96030.4,
    )


@dataclass
class CheckRunEstimateView:
    """How screens and exports show a check run estimate."""

    code: str
    label: str
    grace_days: str
    timezone: str
    rate: str
    partition: str
    row_count: str
    ceiling: str
    status_label: str


def to_check_run_estimate_view(item: CheckRunEstimate) -> CheckRunEstimateView:
    return CheckRunEstimateView(
        code=item.code,
        label=item.label,
        grace_days=str(item.grace_days),
        timezone=item.timezone,
        rate=format(item.rate, ".2f"),
        partition=item.partition,
        row_count=str(item.row_count),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_estimate_views(items: list[CheckRunEstimate]) -> list[CheckRunEstimateView]:
    views: list[CheckRunEstimateView] = []
    for item in items:
        views.append(to_check_run_estimate_view(item))
    return views


def sum_check_run_estimate_view(view: CheckRunEstimateView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_rate = float(view.rate)
    parsed_row_count = int(view.row_count)
    return float(parsed_grace_days) + parsed_rate + float(parsed_row_count)


def normalize_check_run_estimate_code(code: str) -> str:
    """Puts a check run estimate code in its canonical CRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRE-"):
        return clean
    return f"CRE-{clean.replace(' ', '-')}"


def probe_check_run_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_profile_mappings_for_estimate(items: list[ProfileMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_check_run_estimates_from_mapping(items: list[ProfileMapping]) -> list[CheckRunEstimate]:
    out: list[CheckRunEstimate] = []
    for item in items:
        derived = new_check_run_estimate(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_check_run_estimate(item: CheckRunEstimate) -> str:
    return normalize_profile_threshold_code(item.code)
