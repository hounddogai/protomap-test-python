"""Global experiment requests: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.lenient_exposure_tier.exposure_variance import (
    normalize_exposure_variance_code,
)
from acme_data.domains.experimentation.exposure.lenient_exposure_tier.pending_exposure_tier import (
    PendingExposureTier,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalExperimentRequestStatus(StrEnum):
    """Where a global experiment request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalExperimentRequest:
    """One global experiment request, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    timezone: str
    summary: str
    checksum: str
    bytes_scanned: int
    column: str
    sample_rate: float
    status: GlobalExperimentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExperimentRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalExperimentRequestStatus) -> bool:
        match self.status:
            case GlobalExperimentRequestStatus.REQUESTED:
                return next_ == GlobalExperimentRequestStatus.GRANTED or next_ == GlobalExperimentRequestStatus.REVOKED
            case GlobalExperimentRequestStatus.GRANTED:
                return next_ == GlobalExperimentRequestStatus.EXPIRED
            case GlobalExperimentRequestStatus.REVOKED:
                match next_:
                    case GlobalExperimentRequestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExperimentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global experiment request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(self.sample_rate + self.ceiling, 2)

    def copy(self) -> GlobalExperimentRequest:
        return GlobalExperimentRequest(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            timezone=self.timezone,
            summary=self.summary,
            checksum=self.checksum,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_experiment_request(code: str, name: str) -> GlobalExperimentRequest:
    """Starts a global experiment request in status requested."""
    return GlobalExperimentRequest(
        code=code,
        name=name,
        ceiling=0.0,
        timezone="",
        summary="",
        checksum="",
        bytes_scanned=0,
        column="",
        sample_rate=0.0,
        status=GlobalExperimentRequestStatus.REQUESTED,
    )


class GlobalExperimentRequestStore(Protocol):
    """Keeps global experiment requests by code."""

    def find(self, code: str) -> GlobalExperimentRequest | None: ...

    def save(self, item: GlobalExperimentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExperimentRequest]: ...


@dataclass
class MemoryGlobalExperimentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExperimentRequest]
    order: list[str]

    def find(self, code: str) -> GlobalExperimentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExperimentRequest) -> None:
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

    def list(self) -> list[GlobalExperimentRequest]:
        out: list[GlobalExperimentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_experiment_request_store() -> GlobalExperimentRequestStore:
    return MemoryGlobalExperimentRequestStore(items={}, order=[])


@dataclass
class CachedGlobalExperimentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExperimentRequestStore
    entries: dict[str, GlobalExperimentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExperimentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExperimentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExperimentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExperimentRequest]:
        return self.inner.list()


def new_cached_global_experiment_request_store(
    inner: MemoryGlobalExperimentRequestStore,
    ttl: int,
    clock: Clock,
) -> GlobalExperimentRequestStore:
    return CachedGlobalExperimentRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExperimentRequestQuery:
    """Selects global experiment requests. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExperimentRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExperimentRequest]) -> list[GlobalExperimentRequest]:
        matched: list[GlobalExperimentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_experiment_requests(
    store: GlobalExperimentRequestStore,
    query: GlobalExperimentRequestQuery,
) -> list[GlobalExperimentRequest]:
    return query.apply(store.list())


class GlobalExperimentRequestStep(Protocol):
    """One step of the global experiment request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExperimentRequest, value: float) -> float: ...


@dataclass
class GlobalExperimentRequestSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: GlobalExperimentRequest, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class PercentGlobalExperimentRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalExperimentRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalExperimentRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalExperimentRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalExperimentRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExperimentRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameGlobalExperimentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalExperimentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalExperimentRequestEngine:
    """Runs the global experiment request steps in order and keeps a trace of each."""

    steps: list[GlobalExperimentRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalExperimentRequest) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[GlobalExperimentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_experiment_request_engine() -> GlobalExperimentRequestEngine:
    return GlobalExperimentRequestEngine(
        steps=[GlobalExperimentRequestSampleRateOffsetAdjuster(weight=1.46), PercentGlobalExperimentRequestAdjuster(percent=-14.3), MinimumGlobalExperimentRequestAdjuster(minimum=49.8), CapGlobalExperimentRequestAdjuster(cap=30211.0), NameGlobalExperimentRequestAdjuster(factors={"central": 1.37})],
        trace=[],
        floor=1.7,
        ceiling=6655.6,
    )


@dataclass
class GlobalExperimentRequestView:
    """How screens and exports show a global experiment request."""

    code: str
    name: str
    ceiling: str
    timezone: str
    summary_text: str
    checksum_text: str
    bytes_scanned_text: str
    column_text: str
    sample_rate_text: str
    status_label: str


def to_global_experiment_request_view(item: GlobalExperimentRequest) -> GlobalExperimentRequestView:
    return GlobalExperimentRequestView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 120),
        ceiling=format(item.ceiling, ".2f"),
        timezone=item.timezone,
        summary_text=item.summary,
        checksum_text=truncate(item.checksum, 120),
        bytes_scanned_text=str(item.bytes_scanned),
        column_text=item.column,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_experiment_request_views(items: list[GlobalExperimentRequest]) -> list[GlobalExperimentRequestView]:
    views: list[GlobalExperimentRequestView] = []
    for item in items:
        views.append(to_global_experiment_request_view(item))
    return views


def sum_global_experiment_request_view(view: GlobalExperimentRequestView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_ceiling + float(parsed_bytes_scanned) + parsed_sample_rate


@dataclass
class GlobalExperimentRequestReport:
    """Totals of global experiment requests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_global_experiment_request_report(
    title: str,
    items: list[GlobalExperimentRequest],
    clock: Clock,
) -> GlobalExperimentRequestReport:
    groups: dict[str, list[GlobalExperimentRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalExperimentRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return GlobalExperimentRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_experiment_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20755.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20755.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_experiment_request(score: float) -> str:
    """Names the band a global experiment request score falls in."""
    if score < 36.6:
        return "medium"
    if score < 37.6:
        return "watch"
    if score < 45.2:
        return "elevated"
    if score < 59.4:
        return "minimal"
    return "low"


def global_experiment_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_pending_exposure_tiers_for_request(items: list[PendingExposureTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_global_experiment_requests_from_tier(items: list[PendingExposureTier]) -> list[GlobalExperimentRequest]:
    out: list[GlobalExperimentRequest] = []
    for item in items:
        derived = new_global_experiment_request(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_global_experiment_request(item: GlobalExperimentRequest) -> str:
    return normalize_exposure_variance_code(item.code)
