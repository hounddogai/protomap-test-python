"""Scheduled feature view requests: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledFeatureViewRequestStatus(StrEnum):
    """Where a scheduled feature view request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledFeatureViewRequest:
    """One scheduled feature view request, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    source: str
    score: float
    column: str
    summary: str
    checksum: str
    timezone: str
    status: ScheduledFeatureViewRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledFeatureViewRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledFeatureViewRequestStatus) -> bool:
        match self.status:
            case ScheduledFeatureViewRequestStatus.NEW:
                return next_ == ScheduledFeatureViewRequestStatus.RUNNING
            case ScheduledFeatureViewRequestStatus.QUEUED:
                match next_:
                    case ScheduledFeatureViewRequestStatus.RUNNING | ScheduledFeatureViewRequestStatus.FAILED:
                        return True
                return False
            case ScheduledFeatureViewRequestStatus.RUNNING:
                match next_:
                    case ScheduledFeatureViewRequestStatus.FAILED:
                        return True
                return False
            case ScheduledFeatureViewRequestStatus.DONE:
                return next_ == ScheduledFeatureViewRequestStatus.FAILED
        return False

    def move_to(self, next_: ScheduledFeatureViewRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled feature view request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(float(self.attempts) + self.score, 2)

    def copy(self) -> ScheduledFeatureViewRequest:
        return ScheduledFeatureViewRequest(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            source=self.source,
            score=self.score,
            column=self.column,
            summary=self.summary,
            checksum=self.checksum,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_feature_view_request(code: str, label: str) -> ScheduledFeatureViewRequest:
    """Starts a scheduled feature view request in status new."""
    return ScheduledFeatureViewRequest(
        code=code,
        label=label,
        attempts=0,
        source="",
        score=0.0,
        column="",
        summary="",
        checksum="",
        timezone="",
        status=ScheduledFeatureViewRequestStatus.NEW,
    )


class ScheduledFeatureViewRequestRule(Protocol):
    """A rule a scheduled feature view request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledFeatureViewRequest) -> list[str]: ...


@dataclass
class ScheduledFeatureViewRequestRequiredColumnRule:
    message: str

    def check(self, item: ScheduledFeatureViewRequest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledFeatureViewRequestRequiredSourceRule:
    message: str

    def check(self, item: ScheduledFeatureViewRequest) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledFeatureViewRequestCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledFeatureViewRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledFeatureViewRequestValidator:
    """Runs every rule of a scheduled feature view request."""

    rules: list[ScheduledFeatureViewRequestRule]

    def validate(self, item: ScheduledFeatureViewRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledFeatureViewRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledFeatureViewRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_feature_view_request_validator() -> ScheduledFeatureViewRequestValidator:
    return ScheduledFeatureViewRequestValidator(
        rules=[ScheduledFeatureViewRequestRequiredColumnRule(message="scheduled feature view request needs a value"), ScheduledFeatureViewRequestRequiredSourceRule(message="scheduled feature view request needs an entry"), ScheduledFeatureViewRequestCodePrefixRule(prefix="ACM")],
    )


class ScheduledFeatureViewRequestStore(Protocol):
    """Keeps scheduled feature view requests by code."""

    def find(self, code: str) -> ScheduledFeatureViewRequest | None: ...

    def save(self, item: ScheduledFeatureViewRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledFeatureViewRequest]: ...


@dataclass
class MemoryScheduledFeatureViewRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledFeatureViewRequest]
    order: list[str]

    def find(self, code: str) -> ScheduledFeatureViewRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledFeatureViewRequest) -> None:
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

    def list(self) -> list[ScheduledFeatureViewRequest]:
        out: list[ScheduledFeatureViewRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_feature_view_request_store() -> ScheduledFeatureViewRequestStore:
    return MemoryScheduledFeatureViewRequestStore(items={}, order=[])


@dataclass
class CachedScheduledFeatureViewRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledFeatureViewRequestStore
    entries: dict[str, ScheduledFeatureViewRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledFeatureViewRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledFeatureViewRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledFeatureViewRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledFeatureViewRequest]:
        return self.inner.list()


def new_cached_scheduled_feature_view_request_store(
    inner: MemoryScheduledFeatureViewRequestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledFeatureViewRequestStore:
    return CachedScheduledFeatureViewRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledFeatureViewRequestQuery:
    """Selects scheduled feature view requests. Empty fields match all."""

    source: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledFeatureViewRequest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledFeatureViewRequest]) -> list[ScheduledFeatureViewRequest]:
        matched: list[ScheduledFeatureViewRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_feature_view_requests(
    store: ScheduledFeatureViewRequestStore,
    query: ScheduledFeatureViewRequestQuery,
) -> list[ScheduledFeatureViewRequest]:
    return query.apply(store.list())


class ScheduledFeatureViewRequestStep(Protocol):
    """One step of the scheduled feature view request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledFeatureViewRequest, value: float) -> float: ...


@dataclass
class FlaggedScheduledFeatureViewRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledFeatureViewRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceScheduledFeatureViewRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ScheduledFeatureViewRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledFeatureViewRequestAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ScheduledFeatureViewRequest, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class RoundingScheduledFeatureViewRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledFeatureViewRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledFeatureViewRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledFeatureViewRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledFeatureViewRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledFeatureViewRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledFeatureViewRequestEngine:
    """Runs the scheduled feature view request steps in order and keeps a trace of each."""

    steps: list[ScheduledFeatureViewRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledFeatureViewRequest) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledFeatureViewRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_feature_view_request_engine(flags: Registry) -> ScheduledFeatureViewRequestEngine:
    return ScheduledFeatureViewRequestEngine(
        steps=[FlaggedScheduledFeatureViewRequestAdjuster(flags=flags, flag="scheduled-feature-view-request-fallback", percent=-4.7), SourceScheduledFeatureViewRequestAdjuster(factors={"east": 1.38}), ScheduledFeatureViewRequestAttemptsOffsetAdjuster(weight=0.73), RoundingScheduledFeatureViewRequestAdjuster(step=1.0), CapScheduledFeatureViewRequestAdjuster(cap=41291.0), MinimumScheduledFeatureViewRequestAdjuster(minimum=49.3)],
        trace=[],
        floor=3.6,
        ceiling=10834.9,
    )


@dataclass
class ScheduledFeatureViewRequestView:
    """How screens and exports show a scheduled feature view request."""

    code_text: str
    label: str
    attempts_text: str
    source_text: str
    score_text: str
    column_text: str
    summary: str
    checksum: str
    timezone: str
    status_label: str


def to_scheduled_feature_view_request_view(item: ScheduledFeatureViewRequest) -> ScheduledFeatureViewRequestView:
    return ScheduledFeatureViewRequestView(
        code_text=item.code,
        label=truncate(item.label, 64),
        attempts_text=str(item.attempts),
        source_text=item.source,
        score_text=format(item.score, ".2f"),
        column_text=truncate(item.column, 120),
        summary=truncate(item.summary, 80),
        checksum=truncate(item.checksum, 64),
        timezone=truncate(item.timezone, 80),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_feature_view_request_views(
    items: list[ScheduledFeatureViewRequest],
) -> list[ScheduledFeatureViewRequestView]:
    views: list[ScheduledFeatureViewRequestView] = []
    for item in items:
        views.append(to_scheduled_feature_view_request_view(item))
    return views


def sum_scheduled_feature_view_request_view(view: ScheduledFeatureViewRequestView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_score = float(view.score_text)
    return float(parsed_attempts) + parsed_score


@dataclass
class ScheduledFeatureViewRequestReport:
    """Totals of scheduled feature view requests by source."""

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


def build_scheduled_feature_view_request_report(
    title: str,
    items: list[ScheduledFeatureViewRequest],
    clock: Clock,
) -> ScheduledFeatureViewRequestReport:
    groups: dict[str, list[ScheduledFeatureViewRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledFeatureViewRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ScheduledFeatureViewRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledFeatureViewRequestService:
    """Moves scheduled feature view requests through their life cycle and keeps a journal of what it did."""

    store: ScheduledFeatureViewRequestStore
    validator: ScheduledFeatureViewRequestValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledFeatureViewRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled feature view request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledFeatureViewRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled feature view request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledFeatureViewRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled feature view request {code} not found")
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


def new_scheduled_feature_view_request_service(
    store: ScheduledFeatureViewRequestStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledFeatureViewRequestService:
    return ScheduledFeatureViewRequestService(
        store=store,
        validator=default_scheduled_feature_view_request_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_feature_view_request_engine(flags),
    )


def scheduled_feature_view_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_scheduled_feature_view_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_feature_view_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_feature_view_request_code(code: str) -> str:
    """Puts a scheduled feature view request code in its canonical SFVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SFVR-"):
        return clean
    return f"SFVR-{clean.replace(' ', '-')}"
