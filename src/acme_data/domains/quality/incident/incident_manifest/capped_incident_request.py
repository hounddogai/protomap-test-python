"""Capped incident requests: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedIncidentRequestStatus(StrEnum):
    """Where a capped incident request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedIncidentRequest:
    """One capped incident request, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    attempts: int
    duration_minutes: int
    channel: str
    country: str
    discount: float
    margin: float
    summary: str
    status: CappedIncidentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentRequestStatus) -> bool:
        match self.status:
            case CappedIncidentRequestStatus.IDLE:
                return next_ == CappedIncidentRequestStatus.WARMING or next_ == CappedIncidentRequestStatus.READY
            case CappedIncidentRequestStatus.WARMING:
                return next_ == CappedIncidentRequestStatus.DRAINING
            case CappedIncidentRequestStatus.READY:
                match next_:
                    case CappedIncidentRequestStatus.DRAINING | CappedIncidentRequestStatus.STOPPED:
                        return True
                return False
            case CappedIncidentRequestStatus.DRAINING:
                return next_ == CappedIncidentRequestStatus.STOPPED
        return False

    def move_to(self, next_: CappedIncidentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.duration_minutes) + self.margin, 2)

    def copy(self) -> CappedIncidentRequest:
        return CappedIncidentRequest(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            attempts=self.attempts,
            duration_minutes=self.duration_minutes,
            channel=self.channel,
            country=self.country,
            discount=self.discount,
            margin=self.margin,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_incident_request(code: str, title: str) -> CappedIncidentRequest:
    """Starts a capped incident request in status idle."""
    return CappedIncidentRequest(
        code=code,
        title=title,
        owner_team="",
        attempts=0,
        duration_minutes=0,
        channel="",
        country="",
        discount=0.0,
        margin=0.0,
        summary="",
        status=CappedIncidentRequestStatus.IDLE,
    )


class CappedIncidentRequestRule(Protocol):
    """A rule a capped incident request must pass. Check returns its problems, or none."""

    def check(self, item: CappedIncidentRequest) -> list[str]: ...


@dataclass
class CappedIncidentRequestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CappedIncidentRequest) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class CappedIncidentRequestRequiredTitleRule:
    message: str

    def check(self, item: CappedIncidentRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentRequestChannelLengthRule:
    max_length: int

    def check(self, item: CappedIncidentRequest) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIncidentRequestDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentRequest) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentRequestMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedIncidentRequest) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentRequestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: CappedIncidentRequest) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentRequestValidator:
    """Runs every rule of a capped incident request."""

    rules: list[CappedIncidentRequestRule]

    def validate(self, item: CappedIncidentRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedIncidentRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIncidentRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_incident_request_validator() -> CappedIncidentRequestValidator:
    return CappedIncidentRequestValidator(
        rules=[CappedIncidentRequestDiscountRangeRule(min=6.3, max=325.9), CappedIncidentRequestRequiredTitleRule(message="capped incident request needs a value"), CappedIncidentRequestChannelLengthRule(max_length=255), CappedIncidentRequestDurationMinutesRangeRule(min=3600, max=3600), CappedIncidentRequestMarginRangeRule(min=10.0, max=167.7), CappedIncidentRequestAttemptsRangeRule(min=32, max=64)],
    )


class CappedIncidentRequestStore(Protocol):
    """Keeps capped incident requests by code."""

    def find(self, code: str) -> CappedIncidentRequest | None: ...

    def save(self, item: CappedIncidentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIncidentRequest]: ...


@dataclass
class MemoryCappedIncidentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIncidentRequest]
    order: list[str]

    def find(self, code: str) -> CappedIncidentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIncidentRequest) -> None:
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

    def list(self) -> list[CappedIncidentRequest]:
        out: list[CappedIncidentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_incident_request_store() -> CappedIncidentRequestStore:
    return MemoryCappedIncidentRequestStore(items={}, order=[])


@dataclass
class CachedCappedIncidentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIncidentRequestStore
    entries: dict[str, CappedIncidentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIncidentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIncidentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIncidentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIncidentRequest]:
        return self.inner.list()


def new_cached_capped_incident_request_store(
    inner: MemoryCappedIncidentRequestStore,
    ttl: int,
    clock: Clock,
) -> CappedIncidentRequestStore:
    return CachedCappedIncidentRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIncidentRequestQuery:
    """Selects capped incident requests. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIncidentRequest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIncidentRequest]) -> list[CappedIncidentRequest]:
        matched: list[CappedIncidentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_incident_requests(
    store: CappedIncidentRequestStore,
    query: CappedIncidentRequestQuery,
) -> list[CappedIncidentRequest]:
    return query.apply(store.list())


class CappedIncidentRequestModifier(Protocol):
    """One step of the capped incident request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIncidentRequest, value: float) -> float: ...


@dataclass
class FlaggedCappedIncidentRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedIncidentRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedIncidentRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedIncidentRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedIncidentRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedIncidentRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamCappedIncidentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CappedIncidentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCappedIncidentRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedIncidentRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCappedIncidentRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedIncidentRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedIncidentRequestEngine:
    """Runs the capped incident request steps in order and keeps a trace of each."""

    steps: list[CappedIncidentRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedIncidentRequest) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedIncidentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_incident_request_engine(flags: Registry) -> CappedIncidentRequestEngine:
    return CappedIncidentRequestEngine(
        steps=[FlaggedCappedIncidentRequestAdjuster(flags=flags, flag="capped-incident-request-legacy", percent=7.4), PercentCappedIncidentRequestAdjuster(percent=2.7), MinimumCappedIncidentRequestAdjuster(minimum=44.3), OwnerTeamCappedIncidentRequestAdjuster(factors={"south": 0.88, "west": 1.11, "central": 1.37}), CapCappedIncidentRequestAdjuster(cap=17936.0), TieredCappedIncidentRequestAdjuster(bounds=[8289.0, 8741.0, 9194.0], rates=[1.13, 0.81, 1.09])],
        trace=[],
        floor=1.6,
        ceiling=52992.9,
    )


@dataclass
class CappedIncidentRequestView:
    """How screens and exports show a capped incident request."""

    code: str
    title_text: str
    owner_team: str
    attempts: str
    duration_minutes_text: str
    channel_text: str
    country: str
    discount: str
    margin: str
    summary_text: str
    status_label: str


def to_capped_incident_request_view(item: CappedIncidentRequest) -> CappedIncidentRequestView:
    return CappedIncidentRequestView(
        code=item.code,
        title_text=item.title,
        owner_team=truncate(item.owner_team, 80),
        attempts=str(item.attempts),
        duration_minutes_text=str(item.duration_minutes),
        channel_text=item.channel,
        country=item.country,
        discount=format(item.discount, ".2f"),
        margin=format(item.margin, ".2f"),
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_capped_incident_request_views(items: list[CappedIncidentRequest]) -> list[CappedIncidentRequestView]:
    views: list[CappedIncidentRequestView] = []
    for item in items:
        views.append(to_capped_incident_request_view(item))
    return views


def sum_capped_incident_request_view(view: CappedIncidentRequestView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_discount = float(view.discount)
    return float(parsed_attempts) + float(parsed_duration_minutes) + parsed_discount


@dataclass
class CappedIncidentRequestReport:
    """Totals of capped incident requests by owner team."""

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


def build_capped_incident_request_report(
    title: str,
    items: list[CappedIncidentRequest],
    clock: Clock,
) -> CappedIncidentRequestReport:
    groups: dict[str, list[CappedIncidentRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedIncidentRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return CappedIncidentRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_incident_request(score: float) -> str:
    """Names the band a capped incident request score falls in."""
    if score < 1.8:
        return "low"
    if score < 9.0:
        return "ok"
    if score < 46.0:
        return "elevated"
    if score < 96.3:
        return "medium"
    return "minimal"


def merge_capped_incident_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
