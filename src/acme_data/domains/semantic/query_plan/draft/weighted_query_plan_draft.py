"""Weighted query plan drafts: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedQueryPlanDraftStatus(StrEnum):
    """Where a weighted query plan draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedQueryPlanDraft:
    """A weighted query plan draft. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    schema_version: int
    reviewer: str
    duration_minutes: int
    channel: str
    timezone: str
    job_id: str
    watermark: int
    status: WeightedQueryPlanDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQueryPlanDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedQueryPlanDraftStatus) -> bool:
        match self.status:
            case WeightedQueryPlanDraftStatus.REQUESTED:
                match next_:
                    case WeightedQueryPlanDraftStatus.GRANTED | WeightedQueryPlanDraftStatus.EXPIRED:
                        return True
                return False
            case WeightedQueryPlanDraftStatus.GRANTED:
                return next_ == WeightedQueryPlanDraftStatus.REVOKED or next_ == WeightedQueryPlanDraftStatus.EXPIRED
            case WeightedQueryPlanDraftStatus.REVOKED:
                return next_ == WeightedQueryPlanDraftStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedQueryPlanDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted query plan draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted query plan draft'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.updated_at) * float(self.watermark), 2)

    def copy(self) -> WeightedQueryPlanDraft:
        return WeightedQueryPlanDraft(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            channel=self.channel,
            timezone=self.timezone,
            job_id=self.job_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_query_plan_draft(code: str, name: str) -> WeightedQueryPlanDraft:
    """Starts a weighted query plan draft in status requested."""
    return WeightedQueryPlanDraft(
        code=code,
        name=name,
        updated_at=0,
        schema_version=0,
        reviewer="",
        duration_minutes=0,
        channel="",
        timezone="",
        job_id="",
        watermark=0,
        status=WeightedQueryPlanDraftStatus.REQUESTED,
    )


class WeightedQueryPlanDraftRule(Protocol):
    """A rule a weighted query plan draft must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQueryPlanDraft) -> list[str]: ...


@dataclass
class WeightedQueryPlanDraftSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedQueryPlanDraft) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQueryPlanDraftNameLengthRule:
    max_length: int

    def check(self, item: WeightedQueryPlanDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQueryPlanDraftRequiredNameRule:
    message: str

    def check(self, item: WeightedQueryPlanDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryPlanDraftCodeLengthRule:
    max_length: int

    def check(self, item: WeightedQueryPlanDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQueryPlanDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedQueryPlanDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class WeightedQueryPlanDraftValidator:
    """Runs every rule of a weighted query plan draft."""

    rules: list[WeightedQueryPlanDraftRule]

    def validate(self, item: WeightedQueryPlanDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedQueryPlanDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQueryPlanDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_query_plan_draft_validator() -> WeightedQueryPlanDraftValidator:
    return WeightedQueryPlanDraftValidator(
        rules=[WeightedQueryPlanDraftSchemaVersionRangeRule(min=64, max=3600), WeightedQueryPlanDraftNameLengthRule(max_length=1000), WeightedQueryPlanDraftRequiredNameRule(message="weighted query plan draft needs an entry"), WeightedQueryPlanDraftCodeLengthRule(max_length=120), WeightedQueryPlanDraftAllowedCodeRule(allowed=["rolling", "capped"])],
    )


class WeightedQueryPlanDraftStore(Protocol):
    """Keeps weighted query plan drafts by code."""

    def find(self, code: str) -> WeightedQueryPlanDraft | None: ...

    def save(self, item: WeightedQueryPlanDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQueryPlanDraft]: ...


@dataclass
class MemoryWeightedQueryPlanDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQueryPlanDraft]
    order: list[str]

    def find(self, code: str) -> WeightedQueryPlanDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQueryPlanDraft) -> None:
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

    def list(self) -> list[WeightedQueryPlanDraft]:
        out: list[WeightedQueryPlanDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_query_plan_draft_store() -> WeightedQueryPlanDraftStore:
    return MemoryWeightedQueryPlanDraftStore(items={}, order=[])


@dataclass
class CachedWeightedQueryPlanDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQueryPlanDraftStore
    entries: dict[str, WeightedQueryPlanDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQueryPlanDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQueryPlanDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQueryPlanDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQueryPlanDraft]:
        return self.inner.list()


def new_cached_weighted_query_plan_draft_store(
    inner: MemoryWeightedQueryPlanDraftStore,
    ttl: int,
    clock: Clock,
) -> WeightedQueryPlanDraftStore:
    return CachedWeightedQueryPlanDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQueryPlanDraftQuery:
    """Selects weighted query plan drafts. Empty fields match all."""

    channel: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQueryPlanDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQueryPlanDraft]) -> list[WeightedQueryPlanDraft]:
        matched: list[WeightedQueryPlanDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_query_plan_drafts(
    store: WeightedQueryPlanDraftStore,
    query: WeightedQueryPlanDraftQuery,
) -> list[WeightedQueryPlanDraft]:
    return query.apply(store.list())


class WeightedQueryPlanDraftFactor(Protocol):
    """One step of the weighted query plan draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedQueryPlanDraft, value: float) -> float: ...


@dataclass
class ChannelWeightedQueryPlanDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedQueryPlanDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedQueryPlanDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedQueryPlanDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedQueryPlanDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedQueryPlanDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedQueryPlanDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedQueryPlanDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedQueryPlanDraftEngine:
    """Runs the weighted query plan draft steps in order and keeps a trace of each."""

    steps: list[WeightedQueryPlanDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedQueryPlanDraft) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedQueryPlanDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_query_plan_draft_engine() -> WeightedQueryPlanDraftEngine:
    return WeightedQueryPlanDraftEngine(
        steps=[ChannelWeightedQueryPlanDraftAdjuster(factors={"central": 1.09}), CapWeightedQueryPlanDraftAdjuster(cap=40373.0), MinimumWeightedQueryPlanDraftAdjuster(minimum=31.6), PercentWeightedQueryPlanDraftAdjuster(percent=-19.5)],
        trace=[],
        floor=3.8,
        ceiling=46287.9,
    )


@dataclass
class WeightedQueryPlanDraftView:
    """How screens and exports show a weighted query plan draft."""

    code: str
    name: str
    updated_at_text: str
    schema_version: str
    reviewer_text: str
    duration_minutes: str
    channel: str
    timezone_text: str
    job_id: str
    watermark_text: str
    status_label: str


def to_weighted_query_plan_draft_view(item: WeightedQueryPlanDraft) -> WeightedQueryPlanDraftView:
    return WeightedQueryPlanDraftView(
        code=truncate(item.code, 120),
        name=item.name,
        updated_at_text=str(item.updated_at),
        schema_version=str(item.schema_version),
        reviewer_text=item.reviewer,
        duration_minutes=str(item.duration_minutes),
        channel=truncate(item.channel, 64),
        timezone_text=item.timezone,
        job_id=item.job_id,
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_query_plan_draft_views(items: list[WeightedQueryPlanDraft]) -> list[WeightedQueryPlanDraftView]:
    views: list[WeightedQueryPlanDraftView] = []
    for item in items:
        views.append(to_weighted_query_plan_draft_view(item))
    return views


def sum_weighted_query_plan_draft_view(view: WeightedQueryPlanDraftView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_schema_version = int(view.schema_version)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_updated_at) + float(parsed_schema_version) + float(parsed_duration_minutes)


@dataclass
class WeightedQueryPlanDraftReport:
    """Totals of weighted query plan drafts by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_weighted_query_plan_draft_report(
    title: str,
    items: list[WeightedQueryPlanDraft],
    clock: Clock,
) -> WeightedQueryPlanDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedQueryPlanDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_query_plan_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_query_plan_draft_code(code: str) -> str:
    """Puts a weighted query plan draft code in its canonical WQPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WQPD-"):
        return clean
    return f"WQPD-{clean.replace(' ', '-')}"


def weighted_query_plan_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
