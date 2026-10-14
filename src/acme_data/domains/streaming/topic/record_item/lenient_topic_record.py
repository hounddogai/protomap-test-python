"""Lenient topic records: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_bundle.default_topic_draft import (
    DefaultTopicDraft,
    classify_default_topic_draft,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientTopicRecordStatus(StrEnum):
    """Where a lenient topic record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientTopicRecord:
    """One lenient topic record, with what the planners need to act on it."""

    code: str
    label: str
    updated_at: int
    job_id: str
    sample_rate: float
    duration_minutes: int
    window_days: int
    owner_team: str
    sequence: int
    status: LenientTopicRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTopicRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientTopicRecordStatus) -> bool:
        match self.status:
            case LenientTopicRecordStatus.IDLE:
                match next_:
                    case LenientTopicRecordStatus.WARMING:
                        return True
                return False
            case LenientTopicRecordStatus.WARMING:
                match next_:
                    case LenientTopicRecordStatus.DRAINING:
                        return True
                return False
            case LenientTopicRecordStatus.READY:
                return next_ == LenientTopicRecordStatus.DRAINING
            case LenientTopicRecordStatus.DRAINING:
                match next_:
                    case LenientTopicRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTopicRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient topic record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(float(self.updated_at) - float(self.sequence), 2)

    def copy(self) -> LenientTopicRecord:
        return LenientTopicRecord(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            duration_minutes=self.duration_minutes,
            window_days=self.window_days,
            owner_team=self.owner_team,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_topic_record(code: str, label: str) -> LenientTopicRecord:
    """Starts a lenient topic record in status idle."""
    return LenientTopicRecord(
        code=code,
        label=label,
        updated_at=0,
        job_id="",
        sample_rate=0.0,
        duration_minutes=0,
        window_days=0,
        owner_team="",
        sequence=0,
        status=LenientTopicRecordStatus.IDLE,
    )


class LenientTopicRecordRule(Protocol):
    """A rule a lenient topic record must pass. Check returns its problems, or none."""

    def check(self, item: LenientTopicRecord) -> list[str]: ...


@dataclass
class LenientTopicRecordLabelLengthRule:
    max_length: int

    def check(self, item: LenientTopicRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicRecordRequiredLabelRule:
    message: str

    def check(self, item: LenientTopicRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicRecordDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientTopicRecord) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientTopicRecordRequiredCodeRule:
    message: str

    def check(self, item: LenientTopicRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicRecordCodePrefixRule:
    prefix: str

    def check(self, item: LenientTopicRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTopicRecordValidator:
    """Runs every rule of a lenient topic record."""

    rules: list[LenientTopicRecordRule]

    def validate(self, item: LenientTopicRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientTopicRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTopicRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_topic_record_validator() -> LenientTopicRecordValidator:
    return LenientTopicRecordValidator(
        rules=[LenientTopicRecordLabelLengthRule(max_length=86400), LenientTopicRecordRequiredLabelRule(message="lenient topic record needs this field"), LenientTopicRecordDurationMinutesRangeRule(min=16, max=86400), LenientTopicRecordRequiredCodeRule(message="lenient topic record needs a value"), LenientTopicRecordCodePrefixRule(prefix="X")],
    )


class LenientTopicRecordStore(Protocol):
    """Keeps lenient topic records by code."""

    def find(self, code: str) -> LenientTopicRecord | None: ...

    def save(self, item: LenientTopicRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTopicRecord]: ...


@dataclass
class MemoryLenientTopicRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTopicRecord]
    order: list[str]

    def find(self, code: str) -> LenientTopicRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTopicRecord) -> None:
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

    def list(self) -> list[LenientTopicRecord]:
        out: list[LenientTopicRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_topic_record_store() -> LenientTopicRecordStore:
    return MemoryLenientTopicRecordStore(items={}, order=[])


@dataclass
class CachedLenientTopicRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTopicRecordStore
    entries: dict[str, LenientTopicRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTopicRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTopicRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTopicRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTopicRecord]:
        return self.inner.list()


def new_cached_lenient_topic_record_store(
    inner: MemoryLenientTopicRecordStore,
    ttl: int,
    clock: Clock,
) -> LenientTopicRecordStore:
    return CachedLenientTopicRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTopicRecordQuery:
    """Selects lenient topic records. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTopicRecord) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTopicRecord]) -> list[LenientTopicRecord]:
        matched: list[LenientTopicRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_topic_records(
    store: LenientTopicRecordStore,
    query: LenientTopicRecordQuery,
) -> list[LenientTopicRecord]:
    return query.apply(store.list())


@dataclass
class LenientTopicRecordView:
    """How screens and exports show a lenient topic record."""

    code_text: str
    label: str
    updated_at: str
    job_id: str
    sample_rate: str
    duration_minutes_text: str
    window_days: str
    owner_team: str
    sequence: str
    status_label: str


def to_lenient_topic_record_view(item: LenientTopicRecord) -> LenientTopicRecordView:
    return LenientTopicRecordView(
        code_text=item.code,
        label=truncate(item.label, 80),
        updated_at=str(item.updated_at),
        job_id=item.job_id,
        sample_rate=format(item.sample_rate, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        window_days=str(item.window_days),
        owner_team=item.owner_team,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_topic_record_views(items: list[LenientTopicRecord]) -> list[LenientTopicRecordView]:
    views: list[LenientTopicRecordView] = []
    for item in items:
        views.append(to_lenient_topic_record_view(item))
    return views


def sum_lenient_topic_record_view(view: LenientTopicRecordView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_updated_at) + parsed_sample_rate + float(parsed_duration_minutes)


@dataclass
class LenientTopicRecordReport:
    """Totals of lenient topic records by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_lenient_topic_record_report(
    title: str,
    items: list[LenientTopicRecord],
    clock: Clock,
) -> LenientTopicRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientTopicRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_topic_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_lenient_topic_record(score: float) -> str:
    """Names the band a lenient topic record score falls in."""
    if score < 6.1:
        return "ok"
    if score < 19.7:
        return "watch"
    if score < 52.4:
        return "medium"
    if score < 81.7:
        return "low"
    return "critical"


def probe_lenient_topic_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-topic-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_topic_drafts_for_record(items: list[DefaultTopicDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_lenient_topic_records_from_draft(items: list[DefaultTopicDraft]) -> list[LenientTopicRecord]:
    out: list[LenientTopicRecord] = []
    for item in items:
        derived = new_lenient_topic_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_lenient_topic_record(item: LenientTopicRecord) -> str:
    return classify_default_topic_draft(item.effective_load())
