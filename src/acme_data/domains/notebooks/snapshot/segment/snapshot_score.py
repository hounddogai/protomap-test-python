"""Snapshot scores: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SnapshotScoreStatus(StrEnum):
    """Where a snapshot score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SnapshotScore:
    """A snapshot score. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    batch_size: int
    feature_name: str
    status: SnapshotScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SnapshotScoreStatus) -> bool:
        match self.status:
            case SnapshotScoreStatus.IDLE:
                return next_ == SnapshotScoreStatus.READY or next_ == SnapshotScoreStatus.STOPPED
            case SnapshotScoreStatus.WARMING:
                return next_ == SnapshotScoreStatus.STOPPED
            case SnapshotScoreStatus.READY:
                match next_:
                    case SnapshotScoreStatus.STOPPED:
                        return True
                return False
            case SnapshotScoreStatus.DRAINING:
                return next_ == SnapshotScoreStatus.STOPPED
        return False

    def move_to(self, next_: SnapshotScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> SnapshotScore:
        return SnapshotScore(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            batch_size=self.batch_size,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_snapshot_score(code: str, label: str) -> SnapshotScore:
    """Starts a snapshot score in status idle."""
    return SnapshotScore(
        code=code,
        label=label,
        job_id="",
        batch_size=0,
        feature_name="",
        status=SnapshotScoreStatus.IDLE,
    )


class SnapshotScoreRule(Protocol):
    """A rule a snapshot score must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotScore) -> list[str]: ...


@dataclass
class SnapshotScoreJobIdLengthRule:
    max_length: int

    def check(self, item: SnapshotScore) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotScoreRequiredFeatureNameRule:
    message: str

    def check(self, item: SnapshotScore) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotScoreLabelLengthRule:
    max_length: int

    def check(self, item: SnapshotScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotScoreCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotScoreFeatureNameLengthRule:
    max_length: int

    def check(self, item: SnapshotScore) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotScoreBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotScore) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class SnapshotScoreValidator:
    """Runs every rule of a snapshot score."""

    rules: list[SnapshotScoreRule]

    def validate(self, item: SnapshotScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_score_validator() -> SnapshotScoreValidator:
    return SnapshotScoreValidator(
        rules=[SnapshotScoreJobIdLengthRule(max_length=255), SnapshotScoreRequiredFeatureNameRule(message="snapshot score needs an entry"), SnapshotScoreLabelLengthRule(max_length=120), SnapshotScoreCodeLengthRule(max_length=255), SnapshotScoreFeatureNameLengthRule(max_length=3600), SnapshotScoreBatchSizeRangeRule(min=16, max=86400)],
    )


class SnapshotScoreStore(Protocol):
    """Keeps snapshot scores by code."""

    def find(self, code: str) -> SnapshotScore | None: ...

    def save(self, item: SnapshotScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotScore]: ...


@dataclass
class MemorySnapshotScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotScore]
    order: list[str]

    def find(self, code: str) -> SnapshotScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotScore) -> None:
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

    def list(self) -> list[SnapshotScore]:
        out: list[SnapshotScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_score_store() -> SnapshotScoreStore:
    return MemorySnapshotScoreStore(items={}, order=[])


@dataclass
class CachedSnapshotScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotScoreStore
    entries: dict[str, SnapshotScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotScore]:
        return self.inner.list()


def new_cached_snapshot_score_store(inner: MemorySnapshotScoreStore, ttl: int, clock: Clock) -> SnapshotScoreStore:
    return CachedSnapshotScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotScoreQuery:
    """Selects snapshot scores. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotScore]) -> list[SnapshotScore]:
        matched: list[SnapshotScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_scores(store: SnapshotScoreStore, query: SnapshotScoreQuery) -> list[SnapshotScore]:
    return query.apply(store.list())


class SnapshotScoreModifier(Protocol):
    """One step of the snapshot score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotScore, value: float) -> float: ...


@dataclass
class RoundingSnapshotScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotScoreBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: SnapshotScore, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class LabelSnapshotScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SnapshotScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SnapshotScoreEngine:
    """Runs the snapshot score steps in order and keeps a trace of each."""

    steps: list[SnapshotScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_score_engine() -> SnapshotScoreEngine:
    return SnapshotScoreEngine(
        steps=[RoundingSnapshotScoreAdjuster(step=0.1), SnapshotScoreBatchSizeOffsetAdjuster(weight=1.86), LabelSnapshotScoreAdjuster(factors={"online": 1.09, "central": 1.24})],
        trace=[],
        floor=4.0,
        ceiling=80827.4,
    )


@dataclass
class SnapshotScoreView:
    """How screens and exports show a snapshot score."""

    code: str
    label: str
    job_id: str
    batch_size_text: str
    feature_name: str
    status_label: str


def to_snapshot_score_view(item: SnapshotScore) -> SnapshotScoreView:
    return SnapshotScoreView(
        code=truncate(item.code, 40),
        label=item.label,
        job_id=truncate(item.job_id, 120),
        batch_size_text=str(item.batch_size),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_score_views(items: list[SnapshotScore]) -> list[SnapshotScoreView]:
    views: list[SnapshotScoreView] = []
    for item in items:
        views.append(to_snapshot_score_view(item))
    return views


def sum_snapshot_score_view(view: SnapshotScoreView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_batch_size)


@dataclass
class SnapshotScoreReport:
    """Totals of snapshot scores by label."""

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


def build_snapshot_score_report(title: str, items: list[SnapshotScore], clock: Clock) -> SnapshotScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_snapshot_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def snapshot_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def snapshot_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4193.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4193.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_snapshot_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
