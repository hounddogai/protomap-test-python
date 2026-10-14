"""Global metric reservations: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalMetricReservationStatus(StrEnum):
    """Where a global metric reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalMetricReservation:
    """A global metric reservation. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    checksum: str
    threshold: float
    job_id: str
    unit: str
    null_ratio: float
    sample_rate: float
    locale: str
    status: GlobalMetricReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMetricReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalMetricReservationStatus) -> bool:
        match self.status:
            case GlobalMetricReservationStatus.REQUESTED:
                return next_ == GlobalMetricReservationStatus.REVOKED or next_ == GlobalMetricReservationStatus.EXPIRED
            case GlobalMetricReservationStatus.GRANTED:
                match next_:
                    case GlobalMetricReservationStatus.REVOKED:
                        return True
                return False
            case GlobalMetricReservationStatus.REVOKED:
                match next_:
                    case GlobalMetricReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMetricReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global metric reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.threshold, 2)

    def copy(self) -> GlobalMetricReservation:
        return GlobalMetricReservation(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            threshold=self.threshold,
            job_id=self.job_id,
            unit=self.unit,
            null_ratio=self.null_ratio,
            sample_rate=self.sample_rate,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_metric_reservation(code: str, title: str) -> GlobalMetricReservation:
    """Starts a global metric reservation in status requested."""
    return GlobalMetricReservation(
        code=code,
        title=title,
        bytes_scanned=0,
        checksum="",
        threshold=0.0,
        job_id="",
        unit="",
        null_ratio=0.0,
        sample_rate=0.0,
        locale="",
        status=GlobalMetricReservationStatus.REQUESTED,
    )


class GlobalMetricReservationRule(Protocol):
    """A rule a global metric reservation must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMetricReservation) -> list[str]: ...


@dataclass
class GlobalMetricReservationTitleLengthRule:
    max_length: int

    def check(self, item: GlobalMetricReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMetricReservationAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: GlobalMetricReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is missing"]
        return []


@dataclass
class GlobalMetricReservationRequiredCodeRule:
    message: str

    def check(self, item: GlobalMetricReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMetricReservationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: GlobalMetricReservation) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMetricReservationValidator:
    """Runs every rule of a global metric reservation."""

    rules: list[GlobalMetricReservationRule]

    def validate(self, item: GlobalMetricReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMetricReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMetricReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_metric_reservation_validator() -> GlobalMetricReservationValidator:
    return GlobalMetricReservationValidator(
        rules=[GlobalMetricReservationTitleLengthRule(max_length=3600), GlobalMetricReservationAllowedLocaleRule(allowed=[]), GlobalMetricReservationRequiredCodeRule(message="global metric reservation needs a value"), GlobalMetricReservationBytesScannedRangeRule(min=120, max=86400)],
    )


class GlobalMetricReservationStore(Protocol):
    """Keeps global metric reservations by code."""

    def find(self, code: str) -> GlobalMetricReservation | None: ...

    def save(self, item: GlobalMetricReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMetricReservation]: ...


@dataclass
class MemoryGlobalMetricReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMetricReservation]
    order: list[str]

    def find(self, code: str) -> GlobalMetricReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMetricReservation) -> None:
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

    def list(self) -> list[GlobalMetricReservation]:
        out: list[GlobalMetricReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_metric_reservation_store() -> GlobalMetricReservationStore:
    return MemoryGlobalMetricReservationStore(items={}, order=[])


@dataclass
class CachedGlobalMetricReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMetricReservationStore
    entries: dict[str, GlobalMetricReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMetricReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMetricReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMetricReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMetricReservation]:
        return self.inner.list()


def new_cached_global_metric_reservation_store(
    inner: MemoryGlobalMetricReservationStore,
    ttl: int,
    clock: Clock,
) -> GlobalMetricReservationStore:
    return CachedGlobalMetricReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMetricReservationQuery:
    """Selects global metric reservations. Empty fields match all."""

    unit: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMetricReservation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMetricReservation]) -> list[GlobalMetricReservation]:
        matched: list[GlobalMetricReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_metric_reservations(
    store: GlobalMetricReservationStore,
    query: GlobalMetricReservationQuery,
) -> list[GlobalMetricReservation]:
    return query.apply(store.list())


class GlobalMetricReservationAdjuster(Protocol):
    """One step of the global metric reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMetricReservation, value: float) -> float: ...


@dataclass
class MinimumGlobalMetricReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalMetricReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalMetricReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalMetricReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalMetricReservationSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: GlobalMetricReservation, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class UnitGlobalMetricReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: GlobalMetricReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalMetricReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalMetricReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalMetricReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalMetricReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalMetricReservationEngine:
    """Runs the global metric reservation steps in order and keeps a trace of each."""

    steps: list[GlobalMetricReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalMetricReservation) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalMetricReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_metric_reservation_engine() -> GlobalMetricReservationEngine:
    return GlobalMetricReservationEngine(
        steps=[MinimumGlobalMetricReservationAdjuster(minimum=27.5), CapGlobalMetricReservationAdjuster(cap=46520.0), GlobalMetricReservationSampleRateOffsetAdjuster(weight=0.66), UnitGlobalMetricReservationAdjuster(factors={"online": 0.84, "south": 1.26, "east": 1.25}), TieredGlobalMetricReservationAdjuster(bounds=[8798.0, 9218.0], rates=[0.83, 0.98]), RoundingGlobalMetricReservationAdjuster(step=0.05)],
        trace=[],
        floor=3.2,
        ceiling=60171.4,
    )


@dataclass
class GlobalMetricReservationReport:
    """Totals of global metric reservations by unit."""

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


def build_global_metric_reservation_report(
    title: str,
    items: list[GlobalMetricReservation],
    clock: Clock,
) -> GlobalMetricReservationReport:
    groups: dict[str, list[GlobalMetricReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalMetricReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return GlobalMetricReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_global_metric_reservation(score: float) -> str:
    """Names the band a global metric reservation score falls in."""
    if score < 43.2:
        return "elevated"
    if score < 86.3:
        return "high"
    return "minimal"


def probe_global_metric_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-metric-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def global_metric_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
