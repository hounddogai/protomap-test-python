"""Seasonal audit requests: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalAuditRequestStatus(StrEnum):
    """Where a seasonal audit request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalAuditRequest:
    """A seasonal audit request. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    currency: str
    grace_days: int
    pinned: bool
    window_days: int
    status: SeasonalAuditRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAuditRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAuditRequestStatus) -> bool:
        match self.status:
            case SeasonalAuditRequestStatus.IDLE:
                match next_:
                    case SeasonalAuditRequestStatus.READY | SeasonalAuditRequestStatus.DRAINING:
                        return True
                return False
            case SeasonalAuditRequestStatus.WARMING:
                return next_ == SeasonalAuditRequestStatus.READY or next_ == SeasonalAuditRequestStatus.DRAINING
            case SeasonalAuditRequestStatus.READY:
                match next_:
                    case SeasonalAuditRequestStatus.STOPPED:
                        return True
                return False
            case SeasonalAuditRequestStatus.DRAINING:
                return next_ == SeasonalAuditRequestStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalAuditRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal audit request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal audit request'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.window_days) - float(self.grace_days), 2)

    def copy(self) -> SeasonalAuditRequest:
        return SeasonalAuditRequest(
            code=self.code,
            name=self.name,
            limit=self.limit,
            currency=self.currency,
            grace_days=self.grace_days,
            pinned=self.pinned,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_audit_request(code: str, name: str) -> SeasonalAuditRequest:
    """Starts a seasonal audit request in status idle."""
    return SeasonalAuditRequest(
        code=code,
        name=name,
        limit=0,
        currency="",
        grace_days=0,
        pinned=False,
        window_days=0,
        status=SeasonalAuditRequestStatus.IDLE,
    )


class SeasonalAuditRequestRule(Protocol):
    """A rule a seasonal audit request must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAuditRequest) -> list[str]: ...


@dataclass
class SeasonalAuditRequestNameLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditRequestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditRequestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalAuditRequest) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class SeasonalAuditRequestCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalAuditRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalAuditRequestRequiredCodeRule:
    message: str

    def check(self, item: SeasonalAuditRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAuditRequestValidator:
    """Runs every rule of a seasonal audit request."""

    rules: list[SeasonalAuditRequestRule]

    def validate(self, item: SeasonalAuditRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalAuditRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAuditRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_audit_request_validator() -> SeasonalAuditRequestValidator:
    return SeasonalAuditRequestValidator(
        rules=[SeasonalAuditRequestNameLengthRule(max_length=255), SeasonalAuditRequestCodeLengthRule(max_length=3600), SeasonalAuditRequestGraceDaysRangeRule(min=32, max=120), SeasonalAuditRequestCodePrefixRule(prefix="X"), SeasonalAuditRequestRequiredCodeRule(message="seasonal audit request needs a value")],
    )


class SeasonalAuditRequestStore(Protocol):
    """Keeps seasonal audit requests by code."""

    def find(self, code: str) -> SeasonalAuditRequest | None: ...

    def save(self, item: SeasonalAuditRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalAuditRequest]: ...


@dataclass
class MemorySeasonalAuditRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalAuditRequest]
    order: list[str]

    def find(self, code: str) -> SeasonalAuditRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalAuditRequest) -> None:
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

    def list(self) -> list[SeasonalAuditRequest]:
        out: list[SeasonalAuditRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_audit_request_store() -> SeasonalAuditRequestStore:
    return MemorySeasonalAuditRequestStore(items={}, order=[])


@dataclass
class CachedSeasonalAuditRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalAuditRequestStore
    entries: dict[str, SeasonalAuditRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalAuditRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalAuditRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalAuditRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalAuditRequest]:
        return self.inner.list()


def new_cached_seasonal_audit_request_store(
    inner: MemorySeasonalAuditRequestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalAuditRequestStore:
    return CachedSeasonalAuditRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalAuditRequestQuery:
    """Selects seasonal audit requests. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalAuditRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalAuditRequest]) -> list[SeasonalAuditRequest]:
        matched: list[SeasonalAuditRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_audit_requests(
    store: SeasonalAuditRequestStore,
    query: SeasonalAuditRequestQuery,
) -> list[SeasonalAuditRequest]:
    return query.apply(store.list())


class SeasonalAuditRequestModifier(Protocol):
    """One step of the seasonal audit request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalAuditRequest, value: float) -> float: ...


@dataclass
class FlaggedSeasonalAuditRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalAuditRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalAuditRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalAuditRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalAuditRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalAuditRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameSeasonalAuditRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalAuditRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalAuditRequestEngine:
    """Runs the seasonal audit request steps in order and keeps a trace of each."""

    steps: list[SeasonalAuditRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalAuditRequest) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalAuditRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_audit_request_engine(flags: Registry) -> SeasonalAuditRequestEngine:
    return SeasonalAuditRequestEngine(
        steps=[FlaggedSeasonalAuditRequestAdjuster(flags=flags, flag="seasonal-audit-request-rolling", percent=-3.4), RoundingSeasonalAuditRequestAdjuster(step=0.25), PercentSeasonalAuditRequestAdjuster(percent=2.0), NameSeasonalAuditRequestAdjuster(factors={"retail": 0.83, "east": 0.7, "central": 1.34})],
        trace=[],
        floor=1.9,
        ceiling=97735.8,
    )


@dataclass
class SeasonalAuditRequestView:
    """How screens and exports show a seasonal audit request."""

    code_text: str
    name: str
    limit: str
    currency: str
    grace_days: str
    pinned_text: str
    window_days: str
    status_label: str


def to_seasonal_audit_request_view(item: SeasonalAuditRequest) -> SeasonalAuditRequestView:
    return SeasonalAuditRequestView(
        code_text=item.code,
        name=item.name,
        limit=str(item.limit),
        currency=item.currency,
        grace_days=str(item.grace_days),
        pinned_text=f"{item.pinned}",
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_audit_request_views(items: list[SeasonalAuditRequest]) -> list[SeasonalAuditRequestView]:
    views: list[SeasonalAuditRequestView] = []
    for item in items:
        views.append(to_seasonal_audit_request_view(item))
    return views


def sum_seasonal_audit_request_view(view: SeasonalAuditRequestView) -> float:
    parsed_limit = int(view.limit)
    parsed_grace_days = int(view.grace_days)
    parsed_window_days = int(view.window_days)
    return float(parsed_limit) + float(parsed_grace_days) + float(parsed_window_days)


@dataclass
class SeasonalAuditRequestReport:
    """Totals of seasonal audit requests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_audit_request_report(
    title: str,
    items: list[SeasonalAuditRequest],
    clock: Clock,
) -> SeasonalAuditRequestReport:
    groups: dict[str, list[SeasonalAuditRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalAuditRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SeasonalAuditRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_audit_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_audit_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def seasonal_audit_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91084.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91084.0:
            break
        spent += amount
        accepted += 1
    return accepted
