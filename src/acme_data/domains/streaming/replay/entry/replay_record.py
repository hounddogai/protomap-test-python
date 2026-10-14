"""Replay records: the record, its validation rules, stores, calculation, views, reports, and policies."""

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


class ReplayRecordStatus(StrEnum):
    """Where a replay record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ReplayRecord:
    """A replay record. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    retries: int
    rate: float
    description: str
    ratio: float
    archived: bool
    threshold: float
    ends_at: int
    reviewer: str
    status: ReplayRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ReplayRecordStatus) -> bool:
        match self.status:
            case ReplayRecordStatus.DRAFT:
                match next_:
                    case ReplayRecordStatus.ACTIVE:
                        return True
                return False
            case ReplayRecordStatus.PENDING:
                return next_ == ReplayRecordStatus.ACTIVE or next_ == ReplayRecordStatus.CLOSED
            case ReplayRecordStatus.ACTIVE:
                match next_:
                    case ReplayRecordStatus.CLOSED:
                        return True
                return False
            case ReplayRecordStatus.SUSPENDED:
                return next_ == ReplayRecordStatus.CLOSED
        return False

    def move_to(self, next_: ReplayRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.ratio * self.threshold, 2)

    def copy(self) -> ReplayRecord:
        return ReplayRecord(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            retries=self.retries,
            rate=self.rate,
            description=self.description,
            ratio=self.ratio,
            archived=self.archived,
            threshold=self.threshold,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_replay_record(code: str, label: str) -> ReplayRecord:
    """Starts a replay record in status draft."""
    return ReplayRecord(
        code=code,
        label=label,
        job_id="",
        retries=0,
        rate=0.0,
        description="",
        ratio=0.0,
        archived=False,
        threshold=0.0,
        ends_at=0,
        reviewer="",
        status=ReplayRecordStatus.DRAFT,
    )


class ReplayRecordRule(Protocol):
    """A rule a replay record must pass. Check returns its problems, or none."""

    def check(self, item: ReplayRecord) -> list[str]: ...


@dataclass
class ReplayRecordRateRangeRule:
    min: float
    max: float

    def check(self, item: ReplayRecord) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ReplayRecordAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: ReplayRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is too long"]
        return []


@dataclass
class ReplayRecordRequiredLabelRule:
    message: str

    def check(self, item: ReplayRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayRecordCodePrefixRule:
    prefix: str

    def check(self, item: ReplayRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplayRecordThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ReplayRecord) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayRecordValidator:
    """Runs every rule of a replay record."""

    rules: list[ReplayRecordRule]

    def validate(self, item: ReplayRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_record_validator() -> ReplayRecordValidator:
    return ReplayRecordValidator(
        rules=[ReplayRecordRateRangeRule(min=0.5, max=4799.9), ReplayRecordAllowedReviewerRule(allowed=["rolling"]), ReplayRecordRequiredLabelRule(message="replay record needs a value"), ReplayRecordCodePrefixRule(prefix="X"), ReplayRecordThresholdRangeRule(min=1.2, max=1596.3)],
    )


class ReplayRecordStore(Protocol):
    """Keeps replay records by code."""

    def find(self, code: str) -> ReplayRecord | None: ...

    def save(self, item: ReplayRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayRecord]: ...


@dataclass
class MemoryReplayRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayRecord]
    order: list[str]

    def find(self, code: str) -> ReplayRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayRecord) -> None:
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

    def list(self) -> list[ReplayRecord]:
        out: list[ReplayRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_record_store() -> ReplayRecordStore:
    return MemoryReplayRecordStore(items={}, order=[])


@dataclass
class CachedReplayRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayRecordStore
    entries: dict[str, ReplayRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayRecord]:
        return self.inner.list()


def new_cached_replay_record_store(inner: MemoryReplayRecordStore, ttl: int, clock: Clock) -> ReplayRecordStore:
    return CachedReplayRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayRecordQuery:
    """Selects replay records. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayRecord]) -> list[ReplayRecord]:
        matched: list[ReplayRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_records(store: ReplayRecordStore, query: ReplayRecordQuery) -> list[ReplayRecord]:
    return query.apply(store.list())


class ReplayRecordModifier(Protocol):
    """One step of the replay record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayRecord, value: float) -> float: ...


@dataclass
class TieredReplayRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingReplayRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapReplayRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentReplayRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayRecordRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ReplayRecord, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class ReplayRecordEngine:
    """Runs the replay record steps in order and keeps a trace of each."""

    steps: list[ReplayRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ReplayRecord) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ReplayRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_replay_record_engine() -> ReplayRecordEngine:
    return ReplayRecordEngine(
        steps=[TieredReplayRecordAdjuster(bounds=[2597.0, 5133.0], rates=[0.88, 0.82]), RoundingReplayRecordAdjuster(step=0.5), CapReplayRecordAdjuster(cap=32063.0), PercentReplayRecordAdjuster(percent=-18.4), ReplayRecordRateOffsetAdjuster(weight=1.69)],
        trace=[],
        floor=4.0,
        ceiling=67834.0,
    )


@dataclass
class ReplayRecordView:
    """How screens and exports show a replay record."""

    code: str
    label: str
    job_id_text: str
    retries: str
    rate: str
    description: str
    ratio: str
    archived_text: str
    threshold: str
    ends_at: str
    reviewer: str
    status_label: str


def to_replay_record_view(item: ReplayRecord) -> ReplayRecordView:
    return ReplayRecordView(
        code=item.code,
        label=item.label,
        job_id_text=item.job_id,
        retries=str(item.retries),
        rate=format(item.rate, ".2f"),
        description=item.description,
        ratio=format(item.ratio, ".2f"),
        archived_text=f"{item.archived}",
        threshold=format(item.threshold, ".2f"),
        ends_at=str(item.ends_at),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_replay_record_views(items: list[ReplayRecord]) -> list[ReplayRecordView]:
    views: list[ReplayRecordView] = []
    for item in items:
        views.append(to_replay_record_view(item))
    return views


def sum_replay_record_view(view: ReplayRecordView) -> float:
    parsed_retries = int(view.retries)
    parsed_rate = float(view.rate)
    parsed_ratio = float(view.ratio)
    return float(parsed_retries) + parsed_rate + parsed_ratio


@dataclass
class ReplayRecordReport:
    """Totals of replay records by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_replay_record_report(title: str, items: list[ReplayRecord], clock: Clock) -> ReplayRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ReplayRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_replay_record(score: float) -> str:
    """Names the band a replay record score falls in."""
    if score < 64.9:
        return "medium"
    if score < 72.8:
        return "critical"
    if score < 81.0:
        return "high"
    if score < 94.1:
        return "watch"
    return "elevated"


def replay_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def replay_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_replay_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
