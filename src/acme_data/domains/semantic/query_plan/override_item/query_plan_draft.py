"""Query plan drafts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class QueryPlanDraftStatus(StrEnum):
    """Where a query plan draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanDraft:
    """A query plan draft as the query plan team keeps it."""

    code: str
    name: str
    channel: str
    external_ref: str
    weight: float
    segment: str
    window_days: int
    revision: int
    status: QueryPlanDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanDraftStatus) -> bool:
        match self.status:
            case QueryPlanDraftStatus.IDLE:
                return next_ == QueryPlanDraftStatus.WARMING or next_ == QueryPlanDraftStatus.READY
            case QueryPlanDraftStatus.WARMING:
                return next_ == QueryPlanDraftStatus.DRAINING
            case QueryPlanDraftStatus.READY:
                match next_:
                    case QueryPlanDraftStatus.STOPPED:
                        return True
                return False
            case QueryPlanDraftStatus.DRAINING:
                return next_ == QueryPlanDraftStatus.STOPPED
        return False

    def move_to(self, next_: QueryPlanDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'query plan draft'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.weight + float(self.window_days), 2)

    def copy(self) -> QueryPlanDraft:
        return QueryPlanDraft(
            code=self.code,
            name=self.name,
            channel=self.channel,
            external_ref=self.external_ref,
            weight=self.weight,
            segment=self.segment,
            window_days=self.window_days,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_query_plan_draft(code: str, name: str) -> QueryPlanDraft:
    """Starts a query plan draft in status idle."""
    return QueryPlanDraft(
        code=code,
        name=name,
        channel="",
        external_ref="",
        weight=0.0,
        segment="",
        window_days=0,
        revision=0,
        status=QueryPlanDraftStatus.IDLE,
    )


class QueryPlanDraftRule(Protocol):
    """A rule a query plan draft must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanDraft) -> list[str]: ...


@dataclass
class QueryPlanDraftCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanDraftRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanDraftExternalRefLengthRule:
    max_length: int

    def check(self, item: QueryPlanDraft) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanDraftRequiredNameRule:
    message: str

    def check(self, item: QueryPlanDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanDraftWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanDraft) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryPlanDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class QueryPlanDraftValidator:
    """Runs every rule of a query plan draft."""

    rules: list[QueryPlanDraftRule]

    def validate(self, item: QueryPlanDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_draft_validator() -> QueryPlanDraftValidator:
    return QueryPlanDraftValidator(
        rules=[QueryPlanDraftCodePrefixRule(prefix="REF"), QueryPlanDraftRequiredCodeRule(message="query plan draft needs this field"), QueryPlanDraftExternalRefLengthRule(max_length=86400), QueryPlanDraftRequiredNameRule(message="query plan draft needs a value"), QueryPlanDraftWindowDaysRangeRule(min=120, max=1000), QueryPlanDraftAllowedCodeRule(allowed=["adaptive", "capped", "default"])],
    )


class QueryPlanDraftStore(Protocol):
    """Keeps query plan drafts by code."""

    def find(self, code: str) -> QueryPlanDraft | None: ...

    def save(self, item: QueryPlanDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanDraft]: ...


@dataclass
class MemoryQueryPlanDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanDraft]
    order: list[str]

    def find(self, code: str) -> QueryPlanDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanDraft) -> None:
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

    def list(self) -> list[QueryPlanDraft]:
        out: list[QueryPlanDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_draft_store() -> QueryPlanDraftStore:
    return MemoryQueryPlanDraftStore(items={}, order=[])


@dataclass
class CachedQueryPlanDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanDraftStore
    entries: dict[str, QueryPlanDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanDraft]:
        return self.inner.list()


def new_cached_query_plan_draft_store(
    inner: MemoryQueryPlanDraftStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanDraftStore:
    return CachedQueryPlanDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanDraftQuery:
    """Selects query plan drafts. Empty fields match all."""

    channel: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanDraft]) -> list[QueryPlanDraft]:
        matched: list[QueryPlanDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_drafts(store: QueryPlanDraftStore, query: QueryPlanDraftQuery) -> list[QueryPlanDraft]:
    return query.apply(store.list())


class QueryPlanDraftAdjuster(Protocol):
    """One step of the query plan draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanDraft, value: float) -> float: ...


@dataclass
class CapQueryPlanDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQueryPlanDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumQueryPlanDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentQueryPlanDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQueryPlanDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelQueryPlanDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: QueryPlanDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryPlanDraftEngine:
    """Runs the query plan draft steps in order and keeps a trace of each."""

    steps: list[QueryPlanDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryPlanDraft) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_plan_draft_engine(flags: Registry) -> QueryPlanDraftEngine:
    return QueryPlanDraftEngine(
        steps=[CapQueryPlanDraftAdjuster(cap=44120.0), TieredQueryPlanDraftAdjuster(bounds=[4188.0, 4439.0], rates=[0.84, 0.98]), MinimumQueryPlanDraftAdjuster(minimum=41.1), PercentQueryPlanDraftAdjuster(percent=-19.9), FlaggedQueryPlanDraftAdjuster(flags=flags, flag="query-plan-draft-batched", percent=0.4), ChannelQueryPlanDraftAdjuster(factors={"central": 0.8, "north": 1.03, "south": 0.9})],
        trace=[],
        floor=2.0,
        ceiling=48438.5,
    )


@dataclass
class QueryPlanDraftView:
    """How screens and exports show a query plan draft."""

    code: str
    name: str
    channel: str
    external_ref: str
    weight_text: str
    segment: str
    window_days: str
    revision: str
    status_label: str


def to_query_plan_draft_view(item: QueryPlanDraft) -> QueryPlanDraftView:
    return QueryPlanDraftView(
        code=truncate(item.code, 120),
        name=item.name,
        channel=item.channel,
        external_ref=item.external_ref,
        weight_text=format(item.weight, ".2f"),
        segment=truncate(item.segment, 40),
        window_days=str(item.window_days),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_draft_views(items: list[QueryPlanDraft]) -> list[QueryPlanDraftView]:
    views: list[QueryPlanDraftView] = []
    for item in items:
        views.append(to_query_plan_draft_view(item))
    return views


def sum_query_plan_draft_view(view: QueryPlanDraftView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_window_days = int(view.window_days)
    parsed_revision = int(view.revision)
    return parsed_weight + float(parsed_window_days) + float(parsed_revision)


def query_plan_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77226.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77226.0:
            break
        spent += amount
        accepted += 1
    return accepted


def query_plan_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_query_plan_draft_code(code: str) -> str:
    """Puts a query plan draft code in its canonical QPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPD-"):
        return clean
    return f"QPD-{clean.replace(' ', '-')}"
