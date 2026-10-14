"""Manual backfill summaries: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.baseline.legacy_throttle_cycle import normalize_legacy_throttle_cycle_code
from acme_data.domains.ingestion.throttle.baseline.throttle_rollup import ThrottleRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class ManualBackfillSummaryStatus(StrEnum):
    """Where a manual backfill summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualBackfillSummary:
    """A manual backfill summary. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    sample_rate: float
    archived: bool
    duration_minutes: int
    job_id: str
    created_at: int
    channel: str
    margin: float
    schema_version: int
    status: ManualBackfillSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillSummaryStatus) -> bool:
        match self.status:
            case ManualBackfillSummaryStatus.IDLE:
                match next_:
                    case ManualBackfillSummaryStatus.WARMING | ManualBackfillSummaryStatus.DRAINING:
                        return True
                return False
            case ManualBackfillSummaryStatus.WARMING:
                return next_ == ManualBackfillSummaryStatus.READY or next_ == ManualBackfillSummaryStatus.DRAINING
            case ManualBackfillSummaryStatus.READY:
                match next_:
                    case ManualBackfillSummaryStatus.DRAINING | ManualBackfillSummaryStatus.STOPPED:
                        return True
                return False
            case ManualBackfillSummaryStatus.DRAINING:
                match next_:
                    case ManualBackfillSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualBackfillSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) * self.sample_rate, 2)

    def copy(self) -> ManualBackfillSummary:
        return ManualBackfillSummary(
            code=self.code,
            title=self.title,
            weight=self.weight,
            sample_rate=self.sample_rate,
            archived=self.archived,
            duration_minutes=self.duration_minutes,
            job_id=self.job_id,
            created_at=self.created_at,
            channel=self.channel,
            margin=self.margin,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_backfill_summary(code: str, title: str) -> ManualBackfillSummary:
    """Starts a manual backfill summary in status idle."""
    return ManualBackfillSummary(
        code=code,
        title=title,
        weight=0.0,
        sample_rate=0.0,
        archived=False,
        duration_minutes=0,
        job_id="",
        created_at=0,
        channel="",
        margin=0.0,
        schema_version=0,
        status=ManualBackfillSummaryStatus.IDLE,
    )


class ManualBackfillSummaryRule(Protocol):
    """A rule a manual backfill summary must pass. Check returns its problems, or none."""

    def check(self, item: ManualBackfillSummary) -> list[str]: ...


@dataclass
class ManualBackfillSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ManualBackfillSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualBackfillSummaryChannelLengthRule:
    max_length: int

    def check(self, item: ManualBackfillSummary) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualBackfillSummaryJobIdLengthRule:
    max_length: int

    def check(self, item: ManualBackfillSummary) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualBackfillSummaryRequiredTitleRule:
    message: str

    def check(self, item: ManualBackfillSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillSummaryValidator:
    """Runs every rule of a manual backfill summary."""

    rules: list[ManualBackfillSummaryRule]

    def validate(self, item: ManualBackfillSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualBackfillSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBackfillSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_backfill_summary_validator() -> ManualBackfillSummaryValidator:
    return ManualBackfillSummaryValidator(
        rules=[ManualBackfillSummaryCodePrefixRule(prefix="X"), ManualBackfillSummaryChannelLengthRule(max_length=1000), ManualBackfillSummaryJobIdLengthRule(max_length=86400), ManualBackfillSummaryRequiredTitleRule(message="manual backfill summary needs this field")],
    )


class ManualBackfillSummaryStore(Protocol):
    """Keeps manual backfill summaries by code."""

    def find(self, code: str) -> ManualBackfillSummary | None: ...

    def save(self, item: ManualBackfillSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBackfillSummary]: ...


@dataclass
class MemoryManualBackfillSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBackfillSummary]
    order: list[str]

    def find(self, code: str) -> ManualBackfillSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBackfillSummary) -> None:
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

    def list(self) -> list[ManualBackfillSummary]:
        out: list[ManualBackfillSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_backfill_summary_store() -> ManualBackfillSummaryStore:
    return MemoryManualBackfillSummaryStore(items={}, order=[])


@dataclass
class CachedManualBackfillSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBackfillSummaryStore
    entries: dict[str, ManualBackfillSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBackfillSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBackfillSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBackfillSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBackfillSummary]:
        return self.inner.list()


def new_cached_manual_backfill_summary_store(
    inner: MemoryManualBackfillSummaryStore,
    ttl: int,
    clock: Clock,
) -> ManualBackfillSummaryStore:
    return CachedManualBackfillSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBackfillSummaryQuery:
    """Selects manual backfill summaries. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBackfillSummary) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBackfillSummary]) -> list[ManualBackfillSummary]:
        matched: list[ManualBackfillSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_backfill_summaries(
    store: ManualBackfillSummaryStore,
    query: ManualBackfillSummaryQuery,
) -> list[ManualBackfillSummary]:
    return query.apply(store.list())


class ManualBackfillSummaryAdjuster(Protocol):
    """One step of the manual backfill summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBackfillSummary, value: float) -> float: ...


@dataclass
class MinimumManualBackfillSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualBackfillSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualBackfillSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualBackfillSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualBackfillSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualBackfillSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualBackfillSummaryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ManualBackfillSummary, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class ManualBackfillSummaryEngine:
    """Runs the manual backfill summary steps in order and keeps a trace of each."""

    steps: list[ManualBackfillSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualBackfillSummary) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualBackfillSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_backfill_summary_engine(flags: Registry) -> ManualBackfillSummaryEngine:
    return ManualBackfillSummaryEngine(
        steps=[MinimumManualBackfillSummaryAdjuster(minimum=46.9), FlaggedManualBackfillSummaryAdjuster(flags=flags, flag="manual-backfill-summary-global", percent=-1.6), CapManualBackfillSummaryAdjuster(cap=3597.0), ManualBackfillSummaryWeightOffsetAdjuster(weight=1.85)],
        trace=[],
        floor=3.8,
        ceiling=34469.6,
    )


@dataclass
class ManualBackfillSummaryView:
    """How screens and exports show a manual backfill summary."""

    code_text: str
    title_text: str
    weight: str
    sample_rate_text: str
    archived_text: str
    duration_minutes_text: str
    job_id: str
    created_at: str
    channel: str
    margin: str
    schema_version_text: str
    status_label: str


def to_manual_backfill_summary_view(item: ManualBackfillSummary) -> ManualBackfillSummaryView:
    return ManualBackfillSummaryView(
        code_text=item.code,
        title_text=item.title,
        weight=format(item.weight, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        archived_text=f"{item.archived}",
        duration_minutes_text=str(item.duration_minutes),
        job_id=truncate(item.job_id, 40),
        created_at=str(item.created_at),
        channel=item.channel,
        margin=format(item.margin, ".2f"),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_manual_backfill_summary_views(items: list[ManualBackfillSummary]) -> list[ManualBackfillSummaryView]:
    views: list[ManualBackfillSummaryView] = []
    for item in items:
        views.append(to_manual_backfill_summary_view(item))
    return views


def sum_manual_backfill_summary_view(view: ManualBackfillSummaryView) -> float:
    parsed_weight = float(view.weight)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_weight + parsed_sample_rate + float(parsed_duration_minutes)


@dataclass
class ManualBackfillSummaryManager:
    """Moves manual backfill summaries through their life cycle and keeps a journal of what it did."""

    store: ManualBackfillSummaryStore
    validator: ManualBackfillSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ManualBackfillSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualBackfillSummaryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualBackfillSummaryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill summary {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_backfill_summary_manager(
    store: ManualBackfillSummaryStore,
    clock: Clock,
    flags: Registry,
) -> ManualBackfillSummaryManager:
    return ManualBackfillSummaryManager(
        store=store,
        validator=default_manual_backfill_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_backfill_summary_engine(flags),
    )


def classify_manual_backfill_summary(score: float) -> str:
    """Names the band a manual backfill summary score falls in."""
    if score < 56.8:
        return "low"
    if score < 75.8:
        return "critical"
    if score < 85.0:
        return "medium"
    if score < 96.8:
        return "elevated"
    return "high"


def merge_manual_backfill_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_throttle_rollups_for_summary(items: list[ThrottleRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_manual_backfill_summaries_from_rollup(items: list[ThrottleRollup]) -> list[ManualBackfillSummary]:
    out: list[ManualBackfillSummary] = []
    for item in items:
        derived = new_manual_backfill_summary(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_manual_backfill_summary(item: ManualBackfillSummary) -> str:
    return normalize_legacy_throttle_cycle_code(item.code)
