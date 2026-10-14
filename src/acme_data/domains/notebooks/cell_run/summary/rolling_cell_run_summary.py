"""Rolling cell run summaries: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.schedule.default_snapshot_notice import (
    DefaultSnapshotNotice,
    normalize_default_snapshot_notice_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingCellRunSummaryStatus(StrEnum):
    """Where a rolling cell run summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingCellRunSummary:
    """One rolling cell run summary, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    visible: bool
    freshness_hours: int
    category: str
    ceiling: float
    dataset_id: str
    sequence: int
    status: RollingCellRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCellRunSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingCellRunSummaryStatus) -> bool:
        match self.status:
            case RollingCellRunSummaryStatus.NEW:
                return next_ == RollingCellRunSummaryStatus.QUEUED
            case RollingCellRunSummaryStatus.QUEUED:
                return next_ == RollingCellRunSummaryStatus.RUNNING or next_ == RollingCellRunSummaryStatus.FAILED
            case RollingCellRunSummaryStatus.RUNNING:
                return next_ == RollingCellRunSummaryStatus.FAILED
            case RollingCellRunSummaryStatus.DONE:
                return next_ == RollingCellRunSummaryStatus.FAILED
        return False

    def move_to(self, next_: RollingCellRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cell run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling cell run summary'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.freshness_hours) + float(self.sequence), 2)

    def copy(self) -> RollingCellRunSummary:
        return RollingCellRunSummary(
            code=self.code,
            label=self.label,
            region=self.region,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            category=self.category,
            ceiling=self.ceiling,
            dataset_id=self.dataset_id,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_cell_run_summary(code: str, label: str) -> RollingCellRunSummary:
    """Starts a rolling cell run summary in status new."""
    return RollingCellRunSummary(
        code=code,
        label=label,
        region="",
        visible=False,
        freshness_hours=0,
        category="",
        ceiling=0.0,
        dataset_id="",
        sequence=0,
        status=RollingCellRunSummaryStatus.NEW,
    )


class RollingCellRunSummaryRule(Protocol):
    """A rule a rolling cell run summary must pass. Check returns its problems, or none."""

    def check(self, item: RollingCellRunSummary) -> list[str]: ...


@dataclass
class RollingCellRunSummarySequenceRangeRule:
    min: int
    max: int

    def check(self, item: RollingCellRunSummary) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingCellRunSummaryRequiredCodeRule:
    message: str

    def check(self, item: RollingCellRunSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCellRunSummaryCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RollingCellRunSummary) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingCellRunSummaryValidator:
    """Runs every rule of a rolling cell run summary."""

    rules: list[RollingCellRunSummaryRule]

    def validate(self, item: RollingCellRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCellRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCellRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_cell_run_summary_validator() -> RollingCellRunSummaryValidator:
    return RollingCellRunSummaryValidator(
        rules=[RollingCellRunSummarySequenceRangeRule(min=16, max=86400), RollingCellRunSummaryRequiredCodeRule(message="rolling cell run summary needs a value"), RollingCellRunSummaryCeilingRangeRule(min=4.5, max=4490.0)],
    )


class RollingCellRunSummaryStore(Protocol):
    """Keeps rolling cell run summaries by code."""

    def find(self, code: str) -> RollingCellRunSummary | None: ...

    def save(self, item: RollingCellRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCellRunSummary]: ...


@dataclass
class MemoryRollingCellRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCellRunSummary]
    order: list[str]

    def find(self, code: str) -> RollingCellRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCellRunSummary) -> None:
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

    def list(self) -> list[RollingCellRunSummary]:
        out: list[RollingCellRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_cell_run_summary_store() -> RollingCellRunSummaryStore:
    return MemoryRollingCellRunSummaryStore(items={}, order=[])


@dataclass
class CachedRollingCellRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCellRunSummaryStore
    entries: dict[str, RollingCellRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCellRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCellRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCellRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCellRunSummary]:
        return self.inner.list()


def new_cached_rolling_cell_run_summary_store(
    inner: MemoryRollingCellRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> RollingCellRunSummaryStore:
    return CachedRollingCellRunSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCellRunSummaryQuery:
    """Selects rolling cell run summaries. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCellRunSummary) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCellRunSummary]) -> list[RollingCellRunSummary]:
        matched: list[RollingCellRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_cell_run_summaries(
    store: RollingCellRunSummaryStore,
    query: RollingCellRunSummaryQuery,
) -> list[RollingCellRunSummary]:
    return query.apply(store.list())


class RollingCellRunSummaryFactor(Protocol):
    """One step of the rolling cell run summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCellRunSummary, value: float) -> float: ...


@dataclass
class MinimumRollingCellRunSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingCellRunSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionRollingCellRunSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RollingCellRunSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRollingCellRunSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingCellRunSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRollingCellRunSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCellRunSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingCellRunSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingCellRunSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollingCellRunSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingCellRunSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingCellRunSummaryEngine:
    """Runs the rolling cell run summary steps in order and keeps a trace of each."""

    steps: list[RollingCellRunSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingCellRunSummary) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCellRunSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_cell_run_summary_engine(flags: Registry) -> RollingCellRunSummaryEngine:
    return RollingCellRunSummaryEngine(
        steps=[MinimumRollingCellRunSummaryAdjuster(minimum=34.6), RegionRollingCellRunSummaryAdjuster(factors={"east": 1.13, "west": 0.7}), RoundingRollingCellRunSummaryAdjuster(step=1.0), FlaggedRollingCellRunSummaryAdjuster(flags=flags, flag="rolling-cell-run-summary-legacy", percent=-6.6), TieredRollingCellRunSummaryAdjuster(bounds=[970.0, 2720.0, 4440.0, 9024.0], rates=[0.99, 0.81, 0.95, 0.86]), CapRollingCellRunSummaryAdjuster(cap=29373.0)],
        trace=[],
        floor=2.4,
        ceiling=25820.1,
    )


@dataclass
class RollingCellRunSummaryView:
    """How screens and exports show a rolling cell run summary."""

    code: str
    label: str
    region: str
    visible: str
    freshness_hours: str
    category: str
    ceiling: str
    dataset_id: str
    sequence_text: str
    status_label: str


def to_rolling_cell_run_summary_view(item: RollingCellRunSummary) -> RollingCellRunSummaryView:
    return RollingCellRunSummaryView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 64),
        region=truncate(item.region, 120),
        visible=f"{item.visible}",
        freshness_hours=str(item.freshness_hours),
        category=truncate(item.category, 120),
        ceiling=format(item.ceiling, ".2f"),
        dataset_id=item.dataset_id,
        sequence_text=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_cell_run_summary_views(items: list[RollingCellRunSummary]) -> list[RollingCellRunSummaryView]:
    views: list[RollingCellRunSummaryView] = []
    for item in items:
        views.append(to_rolling_cell_run_summary_view(item))
    return views


def sum_rolling_cell_run_summary_view(view: RollingCellRunSummaryView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_ceiling = float(view.ceiling)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_freshness_hours) + parsed_ceiling + float(parsed_sequence)


@dataclass
class RollingCellRunSummaryWorkflow:
    """Moves rolling cell run summaries through their life cycle and keeps a journal of what it did."""

    store: RollingCellRunSummaryStore
    validator: RollingCellRunSummaryValidator
    clock: Clock
    journal: list[str]
    engine: RollingCellRunSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cell run summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingCellRunSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cell run summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingCellRunSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cell run summary {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_cell_run_summary_workflow(
    store: RollingCellRunSummaryStore,
    clock: Clock,
    flags: Registry,
) -> RollingCellRunSummaryWorkflow:
    return RollingCellRunSummaryWorkflow(
        store=store,
        validator=default_rolling_cell_run_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_cell_run_summary_engine(flags),
    )


def classify_rolling_cell_run_summary(score: float) -> str:
    """Names the band a rolling cell run summary score falls in."""
    if score < 62.7:
        return "ok"
    if score < 71.8:
        return "low"
    if score < 74.0:
        return "medium"
    if score < 90.3:
        return "watch"
    return "high"


def probe_rolling_cell_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-cell-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_cell_run_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_default_snapshot_notices_for_summary(items: list[DefaultSnapshotNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_rolling_cell_run_summaries_from_notice(
    items: list[DefaultSnapshotNotice],
) -> list[RollingCellRunSummary]:
    out: list[RollingCellRunSummary] = []
    for item in items:
        derived = new_rolling_cell_run_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_rolling_cell_run_summary(item: RollingCellRunSummary) -> str:
    return normalize_default_snapshot_notice_code(item.code)
