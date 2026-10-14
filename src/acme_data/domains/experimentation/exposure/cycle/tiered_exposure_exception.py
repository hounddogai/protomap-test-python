"""Tiered exposure exceptions: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredExposureExceptionStatus(StrEnum):
    """Where a tiered exposure exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredExposureException:
    """A tiered exposure exception as the exposure team keeps it."""

    code: str
    title: str
    sequence: int
    limit: int
    rate: float
    batch_size: int
    contact_email: str
    segment: str
    column: str
    threshold: float
    status: TieredExposureExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExposureExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredExposureExceptionStatus) -> bool:
        match self.status:
            case TieredExposureExceptionStatus.REQUESTED:
                return next_ == TieredExposureExceptionStatus.GRANTED
            case TieredExposureExceptionStatus.GRANTED:
                return next_ == TieredExposureExceptionStatus.REVOKED or next_ == TieredExposureExceptionStatus.EXPIRED
            case TieredExposureExceptionStatus.REVOKED:
                return next_ == TieredExposureExceptionStatus.EXPIRED
        return False

    def move_to(self, next_: TieredExposureExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered exposure exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_value(self) -> float:
        return round(float(self.batch_size) * self.rate, 2)

    def copy(self) -> TieredExposureException:
        return TieredExposureException(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            limit=self.limit,
            rate=self.rate,
            batch_size=self.batch_size,
            contact_email=self.contact_email,
            segment=self.segment,
            column=self.column,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_exposure_exception(code: str, title: str) -> TieredExposureException:
    """Starts a tiered exposure exception in status requested."""
    return TieredExposureException(
        code=code,
        title=title,
        sequence=0,
        limit=0,
        rate=0.0,
        batch_size=0,
        contact_email="",
        segment="",
        column="",
        threshold=0.0,
        status=TieredExposureExceptionStatus.REQUESTED,
    )


class TieredExposureExceptionStore(Protocol):
    """Keeps tiered exposure exceptions by code."""

    def find(self, code: str) -> TieredExposureException | None: ...

    def save(self, item: TieredExposureException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExposureException]: ...


@dataclass
class MemoryTieredExposureExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExposureException]
    order: list[str]

    def find(self, code: str) -> TieredExposureException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExposureException) -> None:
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

    def list(self) -> list[TieredExposureException]:
        out: list[TieredExposureException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_exposure_exception_store() -> TieredExposureExceptionStore:
    return MemoryTieredExposureExceptionStore(items={}, order=[])


@dataclass
class CachedTieredExposureExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExposureExceptionStore
    entries: dict[str, TieredExposureException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExposureException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExposureException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExposureException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExposureException]:
        return self.inner.list()


def new_cached_tiered_exposure_exception_store(
    inner: MemoryTieredExposureExceptionStore,
    ttl: int,
    clock: Clock,
) -> TieredExposureExceptionStore:
    return CachedTieredExposureExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExposureExceptionQuery:
    """Selects tiered exposure exceptions. Empty fields match all."""

    segment: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExposureException) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExposureException]) -> list[TieredExposureException]:
        matched: list[TieredExposureException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_exposure_exceptions(
    store: TieredExposureExceptionStore,
    query: TieredExposureExceptionQuery,
) -> list[TieredExposureException]:
    return query.apply(store.list())


class TieredExposureExceptionAdjuster(Protocol):
    """One step of the tiered exposure exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExposureException, value: float) -> float: ...


@dataclass
class TieredTieredExposureExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredExposureException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTieredExposureExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredExposureException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExposureExceptionRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredExposureException, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class SegmentTieredExposureExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredExposureException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTieredExposureExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredExposureException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredExposureExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredExposureException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExposureExceptionEngine:
    """Runs the tiered exposure exception steps in order and keeps a trace of each."""

    steps: list[TieredExposureExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredExposureException) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredExposureException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_exposure_exception_engine() -> TieredExposureExceptionEngine:
    return TieredExposureExceptionEngine(
        steps=[TieredTieredExposureExceptionAdjuster(bounds=[1955.0, 6715.0], rates=[1.07, 1.11]), PercentTieredExposureExceptionAdjuster(percent=-17.3), TieredExposureExceptionRateOffsetAdjuster(weight=1.62), SegmentTieredExposureExceptionAdjuster(factors={"south": 1.1, "online": 1.3}), RoundingTieredExposureExceptionAdjuster(step=1.0), MinimumTieredExposureExceptionAdjuster(minimum=44.8)],
        trace=[],
        floor=4.6,
        ceiling=74778.1,
    )


@dataclass
class TieredExposureExceptionView:
    """How screens and exports show a tiered exposure exception."""

    code: str
    title: str
    sequence_text: str
    limit: str
    rate: str
    batch_size_text: str
    contact_email: str
    segment_text: str
    column: str
    threshold_text: str
    status_label: str


def to_tiered_exposure_exception_view(item: TieredExposureException) -> TieredExposureExceptionView:
    return TieredExposureExceptionView(
        code=item.code,
        title=item.title,
        sequence_text=str(item.sequence),
        limit=str(item.limit),
        rate=format(item.rate, ".2f"),
        batch_size_text=str(item.batch_size),
        contact_email=item.contact_email,
        segment_text=item.segment,
        column=item.column,
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_exposure_exception_views(items: list[TieredExposureException]) -> list[TieredExposureExceptionView]:
    views: list[TieredExposureExceptionView] = []
    for item in items:
        views.append(to_tiered_exposure_exception_view(item))
    return views


def sum_tiered_exposure_exception_view(view: TieredExposureExceptionView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_limit = int(view.limit)
    parsed_rate = float(view.rate)
    return float(parsed_sequence) + float(parsed_limit) + parsed_rate


@dataclass
class TieredExposureExceptionReport:
    """Totals of tiered exposure exceptions by segment."""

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


def build_tiered_exposure_exception_report(
    title: str,
    items: list[TieredExposureException],
    clock: Clock,
) -> TieredExposureExceptionReport:
    groups: dict[str, list[TieredExposureException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredExposureException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return TieredExposureExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_exposure_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_tiered_exposure_exception_code(code: str) -> str:
    """Puts a tiered exposure exception code in its canonical TEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TEE-"):
        return clean
    return f"TEE-{clean.replace(' ', '-')}"


def probe_tiered_exposure_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-exposure-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_exposure_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
