"""Join path baselines: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class JoinPathBaselineStatus(StrEnum):
    """Where a join path baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class JoinPathBaseline:
    """The record of a join path baseline and its current status."""

    code: str
    title: str
    tags: list[str]
    segment: str
    rate: float
    watermark: int
    job_id: str
    status: JoinPathBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: JoinPathBaselineStatus) -> bool:
        match self.status:
            case JoinPathBaselineStatus.NEW:
                return next_ == JoinPathBaselineStatus.DONE
            case JoinPathBaselineStatus.QUEUED:
                match next_:
                    case JoinPathBaselineStatus.RUNNING | JoinPathBaselineStatus.FAILED:
                        return True
                return False
            case JoinPathBaselineStatus.RUNNING:
                return next_ == JoinPathBaselineStatus.DONE or next_ == JoinPathBaselineStatus.FAILED
            case JoinPathBaselineStatus.DONE:
                match next_:
                    case JoinPathBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) + self.rate, 2)

    def copy(self) -> JoinPathBaseline:
        return JoinPathBaseline(
            code=self.code,
            title=self.title,
            tags=self.tags,
            segment=self.segment,
            rate=self.rate,
            watermark=self.watermark,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_join_path_baseline(code: str, title: str) -> JoinPathBaseline:
    """Starts a join path baseline in status new."""
    return JoinPathBaseline(
        code=code,
        title=title,
        tags=[],
        segment="",
        rate=0.0,
        watermark=0,
        job_id="",
        status=JoinPathBaselineStatus.NEW,
    )


class JoinPathBaselineRule(Protocol):
    """A rule a join path baseline must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathBaseline) -> list[str]: ...


@dataclass
class JoinPathBaselineTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: JoinPathBaseline) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class JoinPathBaselineWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathBaseline) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathBaselineRequiredCodeRule:
    message: str

    def check(self, item: JoinPathBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathBaselineCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathBaselineRequiredTitleRule:
    message: str

    def check(self, item: JoinPathBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathBaselineValidator:
    """Runs every rule of a join path baseline."""

    rules: list[JoinPathBaselineRule]

    def validate(self, item: JoinPathBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_baseline_validator() -> JoinPathBaselineValidator:
    return JoinPathBaselineValidator(
        rules=[JoinPathBaselineTagsLimitRule(max_count=80, banned=[]), JoinPathBaselineWatermarkRangeRule(min=64, max=255), JoinPathBaselineRequiredCodeRule(message="join path baseline needs this field"), JoinPathBaselineCodeLengthRule(max_length=255), JoinPathBaselineRequiredTitleRule(message="join path baseline needs an entry")],
    )


class JoinPathBaselineStore(Protocol):
    """Keeps join path baselines by code."""

    def find(self, code: str) -> JoinPathBaseline | None: ...

    def save(self, item: JoinPathBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathBaseline]: ...


@dataclass
class MemoryJoinPathBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathBaseline]
    order: list[str]

    def find(self, code: str) -> JoinPathBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathBaseline) -> None:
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

    def list(self) -> list[JoinPathBaseline]:
        out: list[JoinPathBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_baseline_store() -> JoinPathBaselineStore:
    return MemoryJoinPathBaselineStore(items={}, order=[])


@dataclass
class CachedJoinPathBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathBaselineStore
    entries: dict[str, JoinPathBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathBaseline]:
        return self.inner.list()


def new_cached_join_path_baseline_store(
    inner: MemoryJoinPathBaselineStore,
    ttl: int,
    clock: Clock,
) -> JoinPathBaselineStore:
    return CachedJoinPathBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathBaselineQuery:
    """Selects join path baselines. Empty fields match all."""

    segment: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathBaseline) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathBaseline]) -> list[JoinPathBaseline]:
        matched: list[JoinPathBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_baselines(store: JoinPathBaselineStore, query: JoinPathBaselineQuery) -> list[JoinPathBaseline]:
    return query.apply(store.list())


class JoinPathBaselineAdjuster(Protocol):
    """One step of the join path baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathBaseline, value: float) -> float: ...


@dataclass
class FlaggedJoinPathBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentJoinPathBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentJoinPathBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: JoinPathBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingJoinPathBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumJoinPathBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredJoinPathBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class JoinPathBaselineEngine:
    """Runs the join path baseline steps in order and keeps a trace of each."""

    steps: list[JoinPathBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: JoinPathBaseline) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_join_path_baseline_engine(flags: Registry) -> JoinPathBaselineEngine:
    return JoinPathBaselineEngine(
        steps=[FlaggedJoinPathBaselineAdjuster(flags=flags, flag="join-path-baseline-rolling", percent=-1.0), PercentJoinPathBaselineAdjuster(percent=3.9), SegmentJoinPathBaselineAdjuster(factors={"west": 0.95}), RoundingJoinPathBaselineAdjuster(step=5.0), MinimumJoinPathBaselineAdjuster(minimum=21.2), TieredJoinPathBaselineAdjuster(bounds=[354.0, 7666.0, 8849.0], rates=[0.98, 0.96, 0.81])],
        trace=[],
        floor=2.2,
        ceiling=84718.1,
    )


@dataclass
class JoinPathBaselineView:
    """How screens and exports show a join path baseline."""

    code_text: str
    title: str
    segment: str
    rate_text: str
    watermark_text: str
    job_id: str
    status_label: str


def to_join_path_baseline_view(item: JoinPathBaseline) -> JoinPathBaselineView:
    return JoinPathBaselineView(
        code_text=item.code,
        title=item.title,
        segment=truncate(item.segment, 120),
        rate_text=format(item.rate, ".2f"),
        watermark_text=str(item.watermark),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_join_path_baseline_views(items: list[JoinPathBaseline]) -> list[JoinPathBaselineView]:
    views: list[JoinPathBaselineView] = []
    for item in items:
        views.append(to_join_path_baseline_view(item))
    return views


def sum_join_path_baseline_view(view: JoinPathBaselineView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_watermark = int(view.watermark_text)
    return parsed_rate + float(parsed_watermark)


@dataclass
class JoinPathBaselineReport:
    """Totals of join path baselines by segment."""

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


def build_join_path_baseline_report(
    title: str,
    items: list[JoinPathBaseline],
    clock: Clock,
) -> JoinPathBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def join_path_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_join_path_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
