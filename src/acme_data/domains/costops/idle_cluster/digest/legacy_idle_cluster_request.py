"""Legacy idle cluster requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyIdleClusterRequestStatus(StrEnum):
    """Where a legacy idle cluster request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyIdleClusterRequest:
    """The record of a legacy idle cluster request and its current status."""

    code: str
    title: str
    score: float
    attributes: dict[str, str]
    ends_at: int
    watermark: int
    floor_value: float
    row_count: int
    summary: str
    status: LegacyIdleClusterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIdleClusterRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyIdleClusterRequestStatus) -> bool:
        match self.status:
            case LegacyIdleClusterRequestStatus.PLANNED:
                match next_:
                    case LegacyIdleClusterRequestStatus.COMPLETED:
                        return True
                return False
            case LegacyIdleClusterRequestStatus.SCHEDULED:
                match next_:
                    case LegacyIdleClusterRequestStatus.IN_PROGRESS | LegacyIdleClusterRequestStatus.COMPLETED:
                        return True
                return False
            case LegacyIdleClusterRequestStatus.IN_PROGRESS:
                match next_:
                    case LegacyIdleClusterRequestStatus.COMPLETED:
                        return True
                return False
            case LegacyIdleClusterRequestStatus.COMPLETED:
                match next_:
                    case LegacyIdleClusterRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyIdleClusterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy idle cluster request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(self.score + float(self.row_count), 2)

    def copy(self) -> LegacyIdleClusterRequest:
        return LegacyIdleClusterRequest(
            code=self.code,
            title=self.title,
            score=self.score,
            attributes=self.attributes,
            ends_at=self.ends_at,
            watermark=self.watermark,
            floor_value=self.floor_value,
            row_count=self.row_count,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_idle_cluster_request(code: str, title: str) -> LegacyIdleClusterRequest:
    """Starts a legacy idle cluster request in status planned."""
    return LegacyIdleClusterRequest(
        code=code,
        title=title,
        score=0.0,
        attributes={},
        ends_at=0,
        watermark=0,
        floor_value=0.0,
        row_count=0,
        summary="",
        status=LegacyIdleClusterRequestStatus.PLANNED,
    )


class LegacyIdleClusterRequestRule(Protocol):
    """A rule a legacy idle cluster request must pass. Check returns its problems, or none."""

    def check(self, item: LegacyIdleClusterRequest) -> list[str]: ...


@dataclass
class LegacyIdleClusterRequestTitleLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterRequestEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyIdleClusterRequest) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyIdleClusterRequestSummaryLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterRequest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterRequestValidator:
    """Runs every rule of a legacy idle cluster request."""

    rules: list[LegacyIdleClusterRequestRule]

    def validate(self, item: LegacyIdleClusterRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyIdleClusterRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyIdleClusterRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_idle_cluster_request_validator() -> LegacyIdleClusterRequestValidator:
    return LegacyIdleClusterRequestValidator(
        rules=[LegacyIdleClusterRequestTitleLengthRule(max_length=16), LegacyIdleClusterRequestEndsAtRangeRule(min=80, max=255), LegacyIdleClusterRequestSummaryLengthRule(max_length=64)],
    )


class LegacyIdleClusterRequestStore(Protocol):
    """Keeps legacy idle cluster requests by code."""

    def find(self, code: str) -> LegacyIdleClusterRequest | None: ...

    def save(self, item: LegacyIdleClusterRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyIdleClusterRequest]: ...


@dataclass
class MemoryLegacyIdleClusterRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyIdleClusterRequest]
    order: list[str]

    def find(self, code: str) -> LegacyIdleClusterRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyIdleClusterRequest) -> None:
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

    def list(self) -> list[LegacyIdleClusterRequest]:
        out: list[LegacyIdleClusterRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_idle_cluster_request_store() -> LegacyIdleClusterRequestStore:
    return MemoryLegacyIdleClusterRequestStore(items={}, order=[])


@dataclass
class CachedLegacyIdleClusterRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyIdleClusterRequestStore
    entries: dict[str, LegacyIdleClusterRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyIdleClusterRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyIdleClusterRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyIdleClusterRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyIdleClusterRequest]:
        return self.inner.list()


def new_cached_legacy_idle_cluster_request_store(
    inner: MemoryLegacyIdleClusterRequestStore,
    ttl: int,
    clock: Clock,
) -> LegacyIdleClusterRequestStore:
    return CachedLegacyIdleClusterRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyIdleClusterRequestQuery:
    """Selects legacy idle cluster requests. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyIdleClusterRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyIdleClusterRequest]) -> list[LegacyIdleClusterRequest]:
        matched: list[LegacyIdleClusterRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_idle_cluster_requests(
    store: LegacyIdleClusterRequestStore,
    query: LegacyIdleClusterRequestQuery,
) -> list[LegacyIdleClusterRequest]:
    return query.apply(store.list())


class LegacyIdleClusterRequestFactor(Protocol):
    """One step of the legacy idle cluster request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyIdleClusterRequest, value: float) -> float: ...


@dataclass
class TitleLegacyIdleClusterRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyIdleClusterRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLegacyIdleClusterRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyIdleClusterRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyIdleClusterRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyIdleClusterRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyIdleClusterRequestEngine:
    """Runs the legacy idle cluster request steps in order and keeps a trace of each."""

    steps: list[LegacyIdleClusterRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyIdleClusterRequest) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyIdleClusterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_idle_cluster_request_engine(flags: Registry) -> LegacyIdleClusterRequestEngine:
    return LegacyIdleClusterRequestEngine(
        steps=[TitleLegacyIdleClusterRequestAdjuster(factors={"north": 1.11, "west": 0.85}), FlaggedLegacyIdleClusterRequestAdjuster(flags=flags, flag="legacy-idle-cluster-request-fallback", percent=1.9), MinimumLegacyIdleClusterRequestAdjuster(minimum=18.3)],
        trace=[],
        floor=2.4,
        ceiling=87735.8,
    )


@dataclass
class LegacyIdleClusterRequestView:
    """How screens and exports show a legacy idle cluster request."""

    code: str
    title_text: str
    score_text: str
    ends_at: str
    watermark: str
    floor_value_text: str
    row_count: str
    summary_text: str
    status_label: str


def to_legacy_idle_cluster_request_view(item: LegacyIdleClusterRequest) -> LegacyIdleClusterRequestView:
    return LegacyIdleClusterRequestView(
        code=truncate(item.code, 40),
        title_text=truncate(item.title, 64),
        score_text=format(item.score, ".2f"),
        ends_at=str(item.ends_at),
        watermark=str(item.watermark),
        floor_value_text=format(item.floor_value, ".2f"),
        row_count=str(item.row_count),
        summary_text=truncate(item.summary, 80),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_idle_cluster_request_views(
    items: list[LegacyIdleClusterRequest],
) -> list[LegacyIdleClusterRequestView]:
    views: list[LegacyIdleClusterRequestView] = []
    for item in items:
        views.append(to_legacy_idle_cluster_request_view(item))
    return views


def sum_legacy_idle_cluster_request_view(view: LegacyIdleClusterRequestView) -> float:
    parsed_score = float(view.score_text)
    parsed_ends_at = int(view.ends_at)
    parsed_watermark = int(view.watermark)
    return parsed_score + float(parsed_ends_at) + float(parsed_watermark)


@dataclass
class LegacyIdleClusterRequestReport:
    """Totals of legacy idle cluster requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_legacy_idle_cluster_request_report(
    title: str,
    items: list[LegacyIdleClusterRequest],
    clock: Clock,
) -> LegacyIdleClusterRequestReport:
    groups: dict[str, list[LegacyIdleClusterRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyIdleClusterRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return LegacyIdleClusterRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyIdleClusterRequestManager:
    """Moves legacy idle cluster requests through their life cycle and keeps a journal of what it did."""

    store: LegacyIdleClusterRequestStore
    validator: LegacyIdleClusterRequestValidator
    clock: Clock
    journal: list[str]
    engine: LegacyIdleClusterRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster request {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyIdleClusterRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyIdleClusterRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_idle_cluster_request_manager(
    store: LegacyIdleClusterRequestStore,
    clock: Clock,
    flags: Registry,
) -> LegacyIdleClusterRequestManager:
    return LegacyIdleClusterRequestManager(
        store=store,
        validator=default_legacy_idle_cluster_request_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_idle_cluster_request_engine(flags),
    )


def merge_legacy_idle_cluster_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_idle_cluster_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-idle-cluster-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
