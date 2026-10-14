"""Strict notebook requests: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.adjustment.primary_schedule_score import PrimaryScheduleScore
from acme_data.domains.notebooks.schedule.adjustment.schedule_tier import schedule_tier_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictNotebookRequestStatus(StrEnum):
    """Where a strict notebook request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictNotebookRequest:
    """One strict notebook request, with what the planners need to act on it."""

    code: str
    label: str
    batch_size: int
    score: float
    limit: int
    grace_days: int
    channel: str
    unit: str
    status: StrictNotebookRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictNotebookRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictNotebookRequestStatus) -> bool:
        match self.status:
            case StrictNotebookRequestStatus.DRAFT:
                match next_:
                    case StrictNotebookRequestStatus.PENDING | StrictNotebookRequestStatus.CLOSED:
                        return True
                return False
            case StrictNotebookRequestStatus.PENDING:
                match next_:
                    case StrictNotebookRequestStatus.ACTIVE | StrictNotebookRequestStatus.CLOSED:
                        return True
                return False
            case StrictNotebookRequestStatus.ACTIVE:
                match next_:
                    case StrictNotebookRequestStatus.SUSPENDED | StrictNotebookRequestStatus.CLOSED:
                        return True
                return False
            case StrictNotebookRequestStatus.SUSPENDED:
                match next_:
                    case StrictNotebookRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictNotebookRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict notebook request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.batch_size) - float(self.grace_days), 2)

    def copy(self) -> StrictNotebookRequest:
        return StrictNotebookRequest(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            score=self.score,
            limit=self.limit,
            grace_days=self.grace_days,
            channel=self.channel,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_notebook_request(code: str, label: str) -> StrictNotebookRequest:
    """Starts a strict notebook request in status draft."""
    return StrictNotebookRequest(
        code=code,
        label=label,
        batch_size=0,
        score=0.0,
        limit=0,
        grace_days=0,
        channel="",
        unit="",
        status=StrictNotebookRequestStatus.DRAFT,
    )


class StrictNotebookRequestRule(Protocol):
    """A rule a strict notebook request must pass. Check returns its problems, or none."""

    def check(self, item: StrictNotebookRequest) -> list[str]: ...


@dataclass
class StrictNotebookRequestCodeLengthRule:
    max_length: int

    def check(self, item: StrictNotebookRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictNotebookRequestLimitRangeRule:
    min: int
    max: int

    def check(self, item: StrictNotebookRequest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictNotebookRequestRequiredChannelRule:
    message: str

    def check(self, item: StrictNotebookRequest) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookRequestRequiredUnitRule:
    message: str

    def check(self, item: StrictNotebookRequest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookRequestRequiredCodeRule:
    message: str

    def check(self, item: StrictNotebookRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookRequestValidator:
    """Runs every rule of a strict notebook request."""

    rules: list[StrictNotebookRequestRule]

    def validate(self, item: StrictNotebookRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictNotebookRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictNotebookRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_notebook_request_validator() -> StrictNotebookRequestValidator:
    return StrictNotebookRequestValidator(
        rules=[StrictNotebookRequestCodeLengthRule(max_length=86400), StrictNotebookRequestLimitRangeRule(min=255, max=3600), StrictNotebookRequestRequiredChannelRule(message="strict notebook request needs this field"), StrictNotebookRequestRequiredUnitRule(message="strict notebook request needs a value"), StrictNotebookRequestRequiredCodeRule(message="strict notebook request needs this field")],
    )


class StrictNotebookRequestStore(Protocol):
    """Keeps strict notebook requests by code."""

    def find(self, code: str) -> StrictNotebookRequest | None: ...

    def save(self, item: StrictNotebookRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictNotebookRequest]: ...


@dataclass
class MemoryStrictNotebookRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictNotebookRequest]
    order: list[str]

    def find(self, code: str) -> StrictNotebookRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictNotebookRequest) -> None:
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

    def list(self) -> list[StrictNotebookRequest]:
        out: list[StrictNotebookRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_notebook_request_store() -> StrictNotebookRequestStore:
    return MemoryStrictNotebookRequestStore(items={}, order=[])


@dataclass
class CachedStrictNotebookRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictNotebookRequestStore
    entries: dict[str, StrictNotebookRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictNotebookRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictNotebookRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictNotebookRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictNotebookRequest]:
        return self.inner.list()


def new_cached_strict_notebook_request_store(
    inner: MemoryStrictNotebookRequestStore,
    ttl: int,
    clock: Clock,
) -> StrictNotebookRequestStore:
    return CachedStrictNotebookRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictNotebookRequestQuery:
    """Selects strict notebook requests. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictNotebookRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictNotebookRequest]) -> list[StrictNotebookRequest]:
        matched: list[StrictNotebookRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_notebook_requests(
    store: StrictNotebookRequestStore,
    query: StrictNotebookRequestQuery,
) -> list[StrictNotebookRequest]:
    return query.apply(store.list())


class StrictNotebookRequestFactor(Protocol):
    """One step of the strict notebook request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictNotebookRequest, value: float) -> float: ...


@dataclass
class FlaggedStrictNotebookRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictNotebookRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictNotebookRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictNotebookRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStrictNotebookRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictNotebookRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStrictNotebookRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictNotebookRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictNotebookRequestBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: StrictNotebookRequest, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class StrictNotebookRequestEngine:
    """Runs the strict notebook request steps in order and keeps a trace of each."""

    steps: list[StrictNotebookRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictNotebookRequest) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictNotebookRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_notebook_request_engine(flags: Registry) -> StrictNotebookRequestEngine:
    return StrictNotebookRequestEngine(
        steps=[FlaggedStrictNotebookRequestAdjuster(flags=flags, flag="strict-notebook-request-rolling", percent=-3.3), TieredStrictNotebookRequestAdjuster(bounds=[3460.0, 5002.0], rates=[1.03, 0.93]), CapStrictNotebookRequestAdjuster(cap=16349.0), PercentStrictNotebookRequestAdjuster(percent=-8.3), StrictNotebookRequestBatchSizeOffsetAdjuster(weight=1.73)],
        trace=[],
        floor=1.3,
        ceiling=25422.1,
    )


@dataclass
class StrictNotebookRequestView:
    """How screens and exports show a strict notebook request."""

    code: str
    label: str
    batch_size: str
    score: str
    limit_text: str
    grace_days: str
    channel_text: str
    unit: str
    status_label: str


def to_strict_notebook_request_view(item: StrictNotebookRequest) -> StrictNotebookRequestView:
    return StrictNotebookRequestView(
        code=truncate(item.code, 120),
        label=item.label,
        batch_size=str(item.batch_size),
        score=format(item.score, ".2f"),
        limit_text=str(item.limit),
        grace_days=str(item.grace_days),
        channel_text=item.channel,
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_strict_notebook_request_views(items: list[StrictNotebookRequest]) -> list[StrictNotebookRequestView]:
    views: list[StrictNotebookRequestView] = []
    for item in items:
        views.append(to_strict_notebook_request_view(item))
    return views


def sum_strict_notebook_request_view(view: StrictNotebookRequestView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_score = float(view.score)
    parsed_limit = int(view.limit_text)
    return float(parsed_batch_size) + parsed_score + float(parsed_limit)


@dataclass
class StrictNotebookRequestReport:
    """Totals of strict notebook requests by channel."""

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


def build_strict_notebook_request_report(
    title: str,
    items: list[StrictNotebookRequest],
    clock: Clock,
) -> StrictNotebookRequestReport:
    groups: dict[str, list[StrictNotebookRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictNotebookRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return StrictNotebookRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_notebook_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def strict_notebook_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_notebook_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_notebook_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97770.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97770.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_schedule_scores_for_request(items: list[PrimaryScheduleScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_notebook_requests_from_score(items: list[PrimaryScheduleScore]) -> list[StrictNotebookRequest]:
    out: list[StrictNotebookRequest] = []
    for item in items:
        derived = new_strict_notebook_request(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_strict_notebook_request(item: StrictNotebookRequest) -> float:
    return schedule_tier_weight(7, True)
