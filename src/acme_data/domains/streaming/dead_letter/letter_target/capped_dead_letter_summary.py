"""Capped dead letter summaries: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedDeadLetterSummaryStatus(StrEnum):
    """Where a capped dead letter summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedDeadLetterSummary:
    """A capped dead letter summary as the dead letter team keeps it."""

    code: str
    label: str
    grace_days: int
    amount: float
    partition: str
    weight: float
    region: str
    retries: int
    category: str
    status: CappedDeadLetterSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeadLetterSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedDeadLetterSummaryStatus) -> bool:
        match self.status:
            case CappedDeadLetterSummaryStatus.NEW:
                match next_:
                    case CappedDeadLetterSummaryStatus.FAILED:
                        return True
                return False
            case CappedDeadLetterSummaryStatus.QUEUED:
                return next_ == CappedDeadLetterSummaryStatus.RUNNING
            case CappedDeadLetterSummaryStatus.RUNNING:
                match next_:
                    case CappedDeadLetterSummaryStatus.DONE | CappedDeadLetterSummaryStatus.FAILED:
                        return True
                return False
            case CappedDeadLetterSummaryStatus.DONE:
                match next_:
                    case CappedDeadLetterSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedDeadLetterSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped dead letter summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.retries) - float(self.grace_days), 2)

    def copy(self) -> CappedDeadLetterSummary:
        return CappedDeadLetterSummary(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            amount=self.amount,
            partition=self.partition,
            weight=self.weight,
            region=self.region,
            retries=self.retries,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_dead_letter_summary(code: str, label: str) -> CappedDeadLetterSummary:
    """Starts a capped dead letter summary in status new."""
    return CappedDeadLetterSummary(
        code=code,
        label=label,
        grace_days=0,
        amount=0.0,
        partition="",
        weight=0.0,
        region="",
        retries=0,
        category="",
        status=CappedDeadLetterSummaryStatus.NEW,
    )


class CappedDeadLetterSummaryStore(Protocol):
    """Keeps capped dead letter summaries by code."""

    def find(self, code: str) -> CappedDeadLetterSummary | None: ...

    def save(self, item: CappedDeadLetterSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDeadLetterSummary]: ...


@dataclass
class MemoryCappedDeadLetterSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDeadLetterSummary]
    order: list[str]

    def find(self, code: str) -> CappedDeadLetterSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDeadLetterSummary) -> None:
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

    def list(self) -> list[CappedDeadLetterSummary]:
        out: list[CappedDeadLetterSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_dead_letter_summary_store() -> CappedDeadLetterSummaryStore:
    return MemoryCappedDeadLetterSummaryStore(items={}, order=[])


@dataclass
class CachedCappedDeadLetterSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDeadLetterSummaryStore
    entries: dict[str, CappedDeadLetterSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDeadLetterSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDeadLetterSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDeadLetterSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDeadLetterSummary]:
        return self.inner.list()


def new_cached_capped_dead_letter_summary_store(
    inner: MemoryCappedDeadLetterSummaryStore,
    ttl: int,
    clock: Clock,
) -> CappedDeadLetterSummaryStore:
    return CachedCappedDeadLetterSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDeadLetterSummaryQuery:
    """Selects capped dead letter summaries. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDeadLetterSummary) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDeadLetterSummary]) -> list[CappedDeadLetterSummary]:
        matched: list[CappedDeadLetterSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_dead_letter_summaries(
    store: CappedDeadLetterSummaryStore,
    query: CappedDeadLetterSummaryQuery,
) -> list[CappedDeadLetterSummary]:
    return query.apply(store.list())


class CappedDeadLetterSummaryStep(Protocol):
    """One step of the capped dead letter summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedDeadLetterSummary, value: float) -> float: ...


@dataclass
class CappedDeadLetterSummaryGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: CappedDeadLetterSummary, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TieredCappedDeadLetterSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedDeadLetterSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedDeadLetterSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedDeadLetterSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedDeadLetterSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedDeadLetterSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedDeadLetterSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedDeadLetterSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedDeadLetterSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedDeadLetterSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedDeadLetterSummaryEngine:
    """Runs the capped dead letter summary steps in order and keeps a trace of each."""

    steps: list[CappedDeadLetterSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedDeadLetterSummary) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedDeadLetterSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_dead_letter_summary_engine(flags: Registry) -> CappedDeadLetterSummaryEngine:
    return CappedDeadLetterSummaryEngine(
        steps=[CappedDeadLetterSummaryGraceDaysOffsetAdjuster(weight=1.7), TieredCappedDeadLetterSummaryAdjuster(bounds=[2995.0, 9610.0], rates=[1.05, 0.86]), PercentCappedDeadLetterSummaryAdjuster(percent=5.1), CapCappedDeadLetterSummaryAdjuster(cap=37747.0), FlaggedCappedDeadLetterSummaryAdjuster(flags=flags, flag="capped-dead-letter-summary-regional", percent=-7.2), MinimumCappedDeadLetterSummaryAdjuster(minimum=31.4)],
        trace=[],
        floor=4.1,
        ceiling=87029.5,
    )


@dataclass
class CappedDeadLetterSummaryView:
    """How screens and exports show a capped dead letter summary."""

    code: str
    label: str
    grace_days_text: str
    amount: str
    partition: str
    weight: str
    region: str
    retries: str
    category: str
    status_label: str


def to_capped_dead_letter_summary_view(item: CappedDeadLetterSummary) -> CappedDeadLetterSummaryView:
    return CappedDeadLetterSummaryView(
        code=item.code,
        label=item.label,
        grace_days_text=str(item.grace_days),
        amount=format(item.amount, ".2f"),
        partition=truncate(item.partition, 80),
        weight=format(item.weight, ".2f"),
        region=item.region,
        retries=str(item.retries),
        category=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_capped_dead_letter_summary_views(items: list[CappedDeadLetterSummary]) -> list[CappedDeadLetterSummaryView]:
    views: list[CappedDeadLetterSummaryView] = []
    for item in items:
        views.append(to_capped_dead_letter_summary_view(item))
    return views


def sum_capped_dead_letter_summary_view(view: CappedDeadLetterSummaryView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_amount = float(view.amount)
    parsed_weight = float(view.weight)
    return float(parsed_grace_days) + parsed_amount + parsed_weight


@dataclass
class CappedDeadLetterSummaryReport:
    """Totals of capped dead letter summaries by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_capped_dead_letter_summary_report(
    title: str,
    items: list[CappedDeadLetterSummary],
    clock: Clock,
) -> CappedDeadLetterSummaryReport:
    groups: dict[str, list[CappedDeadLetterSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedDeadLetterSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return CappedDeadLetterSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_dead_letter_summary(score: float) -> str:
    """Names the band a capped dead letter summary score falls in."""
    if score < 72.1:
        return "elevated"
    if score < 76.7:
        return "high"
    return "minimal"


def normalize_capped_dead_letter_summary_code(code: str) -> str:
    """Puts a capped dead letter summary code in its canonical CDLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CDLS-"):
        return clean
    return f"CDLS-{clean.replace(' ', '-')}"


def probe_capped_dead_letter_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-dead-letter-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
