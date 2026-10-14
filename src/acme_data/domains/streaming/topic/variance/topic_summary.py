"""Topic summaries: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicSummaryStatus(StrEnum):
    """Where a topic summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TopicSummary:
    """A topic summary. Its code is unique within a tenant."""

    code: str
    name: str
    watermark: int
    source: str
    margin: float
    capacity: int
    notes: str
    locale: str
    version: int
    status: TopicSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TopicSummaryStatus) -> bool:
        match self.status:
            case TopicSummaryStatus.REQUESTED:
                match next_:
                    case TopicSummaryStatus.GRANTED | TopicSummaryStatus.EXPIRED:
                        return True
                return False
            case TopicSummaryStatus.GRANTED:
                return next_ == TopicSummaryStatus.REVOKED
            case TopicSummaryStatus.REVOKED:
                match next_:
                    case TopicSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'topic summary'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.version) - float(self.capacity), 2)

    def copy(self) -> TopicSummary:
        return TopicSummary(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            source=self.source,
            margin=self.margin,
            capacity=self.capacity,
            notes=self.notes,
            locale=self.locale,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_topic_summary(code: str, name: str) -> TopicSummary:
    """Starts a topic summary in status requested."""
    return TopicSummary(
        code=code,
        name=name,
        watermark=0,
        source="",
        margin=0.0,
        capacity=0,
        notes="",
        locale="",
        version=0,
        status=TopicSummaryStatus.REQUESTED,
    )


class TopicSummaryRule(Protocol):
    """A rule a topic summary must pass. Check returns its problems, or none."""

    def check(self, item: TopicSummary) -> list[str]: ...


@dataclass
class TopicSummaryCodePrefixRule:
    prefix: str

    def check(self, item: TopicSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicSummarySourceLengthRule:
    max_length: int

    def check(self, item: TopicSummary) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicSummaryMarginRangeRule:
    min: float
    max: float

    def check(self, item: TopicSummary) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class TopicSummaryNameLengthRule:
    max_length: int

    def check(self, item: TopicSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicSummaryCodeLengthRule:
    max_length: int

    def check(self, item: TopicSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicSummaryValidator:
    """Runs every rule of a topic summary."""

    rules: list[TopicSummaryRule]

    def validate(self, item: TopicSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_summary_validator() -> TopicSummaryValidator:
    return TopicSummaryValidator(
        rules=[TopicSummaryCodePrefixRule(prefix="OPS"), TopicSummarySourceLengthRule(max_length=86400), TopicSummaryMarginRangeRule(min=6.8, max=468.9), TopicSummaryNameLengthRule(max_length=80), TopicSummaryCodeLengthRule(max_length=1000)],
    )


class TopicSummaryStore(Protocol):
    """Keeps topic summaries by code."""

    def find(self, code: str) -> TopicSummary | None: ...

    def save(self, item: TopicSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicSummary]: ...


@dataclass
class MemoryTopicSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicSummary]
    order: list[str]

    def find(self, code: str) -> TopicSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicSummary) -> None:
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

    def list(self) -> list[TopicSummary]:
        out: list[TopicSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_summary_store() -> TopicSummaryStore:
    return MemoryTopicSummaryStore(items={}, order=[])


@dataclass
class CachedTopicSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicSummaryStore
    entries: dict[str, TopicSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicSummary]:
        return self.inner.list()


def new_cached_topic_summary_store(inner: MemoryTopicSummaryStore, ttl: int, clock: Clock) -> TopicSummaryStore:
    return CachedTopicSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicSummaryQuery:
    """Selects topic summaries. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicSummary]) -> list[TopicSummary]:
        matched: list[TopicSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_summaries(store: TopicSummaryStore, query: TopicSummaryQuery) -> list[TopicSummary]:
    return query.apply(store.list())


class TopicSummaryModifier(Protocol):
    """One step of the topic summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicSummary, value: float) -> float: ...


@dataclass
class RoundingTopicSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTopicSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTopicSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TopicSummaryCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: TopicSummary, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class TopicSummaryEngine:
    """Runs the topic summary steps in order and keeps a trace of each."""

    steps: list[TopicSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicSummary) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_summary_engine(flags: Registry) -> TopicSummaryEngine:
    return TopicSummaryEngine(
        steps=[RoundingTopicSummaryAdjuster(step=1.0), FlaggedTopicSummaryAdjuster(flags=flags, flag="topic-summary-lenient", percent=9.1), CapTopicSummaryAdjuster(cap=21187.0), TopicSummaryCapacityOffsetAdjuster(weight=1.0)],
        trace=[],
        floor=4.6,
        ceiling=7889.8,
    )


@dataclass
class TopicSummaryView:
    """How screens and exports show a topic summary."""

    code: str
    name_text: str
    watermark_text: str
    source: str
    margin: str
    capacity: str
    notes: str
    locale: str
    version_text: str
    status_label: str


def to_topic_summary_view(item: TopicSummary) -> TopicSummaryView:
    return TopicSummaryView(
        code=truncate(item.code, 40),
        name_text=item.name,
        watermark_text=str(item.watermark),
        source=item.source,
        margin=format(item.margin, ".2f"),
        capacity=str(item.capacity),
        notes=truncate(item.notes, 120),
        locale=truncate(item.locale, 80),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_topic_summary_views(items: list[TopicSummary]) -> list[TopicSummaryView]:
    views: list[TopicSummaryView] = []
    for item in items:
        views.append(to_topic_summary_view(item))
    return views


def sum_topic_summary_view(view: TopicSummaryView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_margin = float(view.margin)
    parsed_capacity = int(view.capacity)
    return float(parsed_watermark) + parsed_margin + float(parsed_capacity)


@dataclass
class TopicSummaryReport:
    """Totals of topic summaries by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_topic_summary_report(title: str, items: list[TopicSummary], clock: Clock) -> TopicSummaryReport:
    groups: dict[str, list[TopicSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return TopicSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def topic_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18115.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18115.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_topic_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
