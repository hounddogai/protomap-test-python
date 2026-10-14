"""Query cost templates: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostTemplateStatus(StrEnum):
    """Where a query cost template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryCostTemplate:
    """A query cost template as the query cost team keeps it."""

    code: str
    label: str
    owner_team: str
    timezone: str
    country: str
    approved: bool
    partition: str
    null_ratio: float
    created_at: int
    status: QueryCostTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostTemplateStatus) -> bool:
        match self.status:
            case QueryCostTemplateStatus.REQUESTED:
                return next_ == QueryCostTemplateStatus.GRANTED or next_ == QueryCostTemplateStatus.EXPIRED
            case QueryCostTemplateStatus.GRANTED:
                return next_ == QueryCostTemplateStatus.REVOKED
            case QueryCostTemplateStatus.REVOKED:
                return next_ == QueryCostTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: QueryCostTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(self.null_ratio + float(self.created_at), 2)

    def copy(self) -> QueryCostTemplate:
        return QueryCostTemplate(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            timezone=self.timezone,
            country=self.country,
            approved=self.approved,
            partition=self.partition,
            null_ratio=self.null_ratio,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_query_cost_template(code: str, label: str) -> QueryCostTemplate:
    """Starts a query cost template in status requested."""
    return QueryCostTemplate(
        code=code,
        label=label,
        owner_team="",
        timezone="",
        country="",
        approved=False,
        partition="",
        null_ratio=0.0,
        created_at=0,
        status=QueryCostTemplateStatus.REQUESTED,
    )


class QueryCostTemplateRule(Protocol):
    """A rule a query cost template must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostTemplate) -> list[str]: ...


@dataclass
class QueryCostTemplateLabelLengthRule:
    max_length: int

    def check(self, item: QueryCostTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostTemplateRequiredTimezoneRule:
    message: str

    def check(self, item: QueryCostTemplate) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostTemplateCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostTemplateRequiredLabelRule:
    message: str

    def check(self, item: QueryCostTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostTemplateNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostTemplate) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostTemplateValidator:
    """Runs every rule of a query cost template."""

    rules: list[QueryCostTemplateRule]

    def validate(self, item: QueryCostTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_template_validator() -> QueryCostTemplateValidator:
    return QueryCostTemplateValidator(
        rules=[QueryCostTemplateLabelLengthRule(max_length=64), QueryCostTemplateRequiredTimezoneRule(message="query cost template needs a value"), QueryCostTemplateCodePrefixRule(prefix="OPS"), QueryCostTemplateRequiredLabelRule(message="query cost template needs this field"), QueryCostTemplateNullRatioRangeRule(min=5.8, max=3980.5)],
    )


class QueryCostTemplateStore(Protocol):
    """Keeps query cost templates by code."""

    def find(self, code: str) -> QueryCostTemplate | None: ...

    def save(self, item: QueryCostTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostTemplate]: ...


@dataclass
class MemoryQueryCostTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostTemplate]
    order: list[str]

    def find(self, code: str) -> QueryCostTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostTemplate) -> None:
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

    def list(self) -> list[QueryCostTemplate]:
        out: list[QueryCostTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_template_store() -> QueryCostTemplateStore:
    return MemoryQueryCostTemplateStore(items={}, order=[])


@dataclass
class CachedQueryCostTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostTemplateStore
    entries: dict[str, QueryCostTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostTemplate]:
        return self.inner.list()


def new_cached_query_cost_template_store(
    inner: MemoryQueryCostTemplateStore,
    ttl: int,
    clock: Clock,
) -> QueryCostTemplateStore:
    return CachedQueryCostTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostTemplateQuery:
    """Selects query cost templates. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostTemplate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostTemplate]) -> list[QueryCostTemplate]:
        matched: list[QueryCostTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_templates(
    store: QueryCostTemplateStore,
    query: QueryCostTemplateQuery,
) -> list[QueryCostTemplate]:
    return query.apply(store.list())


class QueryCostTemplateAdjuster(Protocol):
    """One step of the query cost template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostTemplate, value: float) -> float: ...


@dataclass
class CapQueryCostTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamQueryCostTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: QueryCostTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumQueryCostTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryCostTemplateEngine:
    """Runs the query cost template steps in order and keeps a trace of each."""

    steps: list[QueryCostTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostTemplate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_template_engine() -> QueryCostTemplateEngine:
    return QueryCostTemplateEngine(
        steps=[CapQueryCostTemplateAdjuster(cap=38808.0), OwnerTeamQueryCostTemplateAdjuster(factors={"west": 0.9}), MinimumQueryCostTemplateAdjuster(minimum=7.1)],
        trace=[],
        floor=2.8,
        ceiling=4448.8,
    )


@dataclass
class QueryCostTemplateView:
    """How screens and exports show a query cost template."""

    code: str
    label: str
    owner_team: str
    timezone: str
    country_text: str
    approved: str
    partition: str
    null_ratio: str
    created_at: str
    status_label: str


def to_query_cost_template_view(item: QueryCostTemplate) -> QueryCostTemplateView:
    return QueryCostTemplateView(
        code=truncate(item.code, 64),
        label=item.label,
        owner_team=item.owner_team,
        timezone=item.timezone,
        country_text=item.country,
        approved=f"{item.approved}",
        partition=truncate(item.partition, 40),
        null_ratio=format(item.null_ratio, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_template_views(items: list[QueryCostTemplate]) -> list[QueryCostTemplateView]:
    views: list[QueryCostTemplateView] = []
    for item in items:
        views.append(to_query_cost_template_view(item))
    return views


def sum_query_cost_template_view(view: QueryCostTemplateView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_created_at = int(view.created_at)
    return parsed_null_ratio + float(parsed_created_at)


@dataclass
class QueryCostTemplateManager:
    """Moves query cost templates through their life cycle and keeps a journal of what it did."""

    store: QueryCostTemplateStore
    validator: QueryCostTemplateValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost template {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostTemplateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostTemplateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost template {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_query_cost_template_manager(store: QueryCostTemplateStore, clock: Clock) -> QueryCostTemplateManager:
    return QueryCostTemplateManager(
        store=store,
        validator=default_query_cost_template_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_template_engine(),
    )


def probe_query_cost_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_query_cost_template(score: float) -> str:
    """Names the band a query cost template score falls in."""
    if score < 27.7:
        return "elevated"
    if score < 94.8:
        return "minimal"
    if score < 95.0:
        return "high"
    return "watch"


def merge_query_cost_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
