"""Query plan notices: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.template.adaptive_join_path_template import (
    AdaptiveJoinPathTemplate,
    classify_adaptive_join_path_template,
)
from acme_data.domains.semantic.measure.snapshot.measure_snapshot import MeasureSnapshot, classify_measure_snapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QueryPlanNoticeStatus(StrEnum):
    """Where a query plan notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryPlanNotice:
    """A query plan notice. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    description: str
    dataset_id: str
    batch_size: int
    amount: float
    channel: str
    minimum: float
    status: QueryPlanNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanNoticeStatus) -> bool:
        match self.status:
            case QueryPlanNoticeStatus.NEW:
                return next_ == QueryPlanNoticeStatus.QUEUED or next_ == QueryPlanNoticeStatus.DONE
            case QueryPlanNoticeStatus.QUEUED:
                return next_ == QueryPlanNoticeStatus.DONE or next_ == QueryPlanNoticeStatus.FAILED
            case QueryPlanNoticeStatus.RUNNING:
                return next_ == QueryPlanNoticeStatus.DONE or next_ == QueryPlanNoticeStatus.FAILED
            case QueryPlanNoticeStatus.DONE:
                match next_:
                    case QueryPlanNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query plan notice'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.amount - self.minimum, 2)

    def copy(self) -> QueryPlanNotice:
        return QueryPlanNotice(
            code=self.code,
            title=self.title,
            archived=self.archived,
            description=self.description,
            dataset_id=self.dataset_id,
            batch_size=self.batch_size,
            amount=self.amount,
            channel=self.channel,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_query_plan_notice(code: str, title: str) -> QueryPlanNotice:
    """Starts a query plan notice in status new."""
    return QueryPlanNotice(
        code=code,
        title=title,
        archived=False,
        description="",
        dataset_id="",
        batch_size=0,
        amount=0.0,
        channel="",
        minimum=0.0,
        status=QueryPlanNoticeStatus.NEW,
    )


class QueryPlanNoticeRule(Protocol):
    """A rule a query plan notice must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanNotice) -> list[str]: ...


@dataclass
class QueryPlanNoticeRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanNoticeCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanNoticeAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: QueryPlanNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is not allowed"]
        return []


@dataclass
class QueryPlanNoticeAmountRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanNotice) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanNoticeDatasetIdLengthRule:
    max_length: int

    def check(self, item: QueryPlanNotice) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanNoticeValidator:
    """Runs every rule of a query plan notice."""

    rules: list[QueryPlanNoticeRule]

    def validate(self, item: QueryPlanNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_notice_validator() -> QueryPlanNoticeValidator:
    return QueryPlanNoticeValidator(
        rules=[QueryPlanNoticeRequiredCodeRule(message="query plan notice needs an entry"), QueryPlanNoticeCodeLengthRule(max_length=64), QueryPlanNoticeAllowedDescriptionRule(allowed=["weighted", "global", "primary"]), QueryPlanNoticeAmountRangeRule(min=0.8, max=2386.4), QueryPlanNoticeDatasetIdLengthRule(max_length=86400)],
    )


class QueryPlanNoticeStore(Protocol):
    """Keeps query plan notices by code."""

    def find(self, code: str) -> QueryPlanNotice | None: ...

    def save(self, item: QueryPlanNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanNotice]: ...


@dataclass
class MemoryQueryPlanNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanNotice]
    order: list[str]

    def find(self, code: str) -> QueryPlanNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanNotice) -> None:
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

    def list(self) -> list[QueryPlanNotice]:
        out: list[QueryPlanNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_notice_store() -> QueryPlanNoticeStore:
    return MemoryQueryPlanNoticeStore(items={}, order=[])


@dataclass
class CachedQueryPlanNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanNoticeStore
    entries: dict[str, QueryPlanNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanNotice]:
        return self.inner.list()


def new_cached_query_plan_notice_store(
    inner: MemoryQueryPlanNoticeStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanNoticeStore:
    return CachedQueryPlanNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanNoticeQuery:
    """Selects query plan notices. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanNotice) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanNotice]) -> list[QueryPlanNotice]:
        matched: list[QueryPlanNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_notices(store: QueryPlanNoticeStore, query: QueryPlanNoticeQuery) -> list[QueryPlanNotice]:
    return query.apply(store.list())


class QueryPlanNoticeModifier(Protocol):
    """One step of the query plan notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanNotice, value: float) -> float: ...


@dataclass
class QueryPlanNoticeMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: QueryPlanNotice, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class ChannelQueryPlanNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: QueryPlanNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQueryPlanNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryPlanNoticeEngine:
    """Runs the query plan notice steps in order and keeps a trace of each."""

    steps: list[QueryPlanNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanNotice) -> float:
        current = item.net_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_notice_engine() -> QueryPlanNoticeEngine:
    return QueryPlanNoticeEngine(
        steps=[QueryPlanNoticeMinimumOffsetAdjuster(weight=1.84), ChannelQueryPlanNoticeAdjuster(factors={"east": 1.24, "central": 0.76, "north": 0.73}), TieredQueryPlanNoticeAdjuster(bounds=[5451.0, 6543.0, 7939.0, 8960.0], rates=[1.16, 0.99, 1.09, 0.97])],
        trace=[],
        floor=3.1,
        ceiling=99998.8,
    )


@dataclass
class QueryPlanNoticeView:
    """How screens and exports show a query plan notice."""

    code_text: str
    title: str
    archived: str
    description: str
    dataset_id: str
    batch_size: str
    amount: str
    channel: str
    minimum: str
    status_label: str


def to_query_plan_notice_view(item: QueryPlanNotice) -> QueryPlanNoticeView:
    return QueryPlanNoticeView(
        code_text=item.code,
        title=item.title,
        archived=f"{item.archived}",
        description=truncate(item.description, 64),
        dataset_id=truncate(item.dataset_id, 40),
        batch_size=str(item.batch_size),
        amount=format(item.amount, ".2f"),
        channel=item.channel,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_notice_views(items: list[QueryPlanNotice]) -> list[QueryPlanNoticeView]:
    views: list[QueryPlanNoticeView] = []
    for item in items:
        views.append(to_query_plan_notice_view(item))
    return views


def sum_query_plan_notice_view(view: QueryPlanNoticeView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_amount = float(view.amount)
    parsed_minimum = float(view.minimum)
    return float(parsed_batch_size) + parsed_amount + parsed_minimum


@dataclass
class QueryPlanNoticeManager:
    """Moves query plan notices through their life cycle and keeps a journal of what it did."""

    store: QueryPlanNoticeStore
    validator: QueryPlanNoticeValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan notice {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_query_plan_notice_manager(store: QueryPlanNoticeStore, clock: Clock) -> QueryPlanNoticeManager:
    return QueryPlanNoticeManager(
        store=store,
        validator=default_query_plan_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_notice_engine(),
    )


def normalize_query_plan_notice_code(code: str) -> str:
    """Puts a query plan notice code in its canonical QPN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPN-"):
        return clean
    return f"QPN-{clean.replace(' ', '-')}"


def query_plan_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_query_plan_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_join_path_templates_for_notice(items: list[AdaptiveJoinPathTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_query_plan_notices_from_template(items: list[AdaptiveJoinPathTemplate]) -> list[QueryPlanNotice]:
    out: list[QueryPlanNotice] = []
    for item in items:
        derived = new_query_plan_notice(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_query_plan_notice(item: QueryPlanNotice) -> str:
    return classify_adaptive_join_path_template(item.net_exposure())


def summarize_measure_snapshots_for_notice(items: list[MeasureSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_query_plan_notices_from_snapshot(items: list[MeasureSnapshot]) -> list[QueryPlanNotice]:
    out: list[QueryPlanNotice] = []
    for item in items:
        derived = new_query_plan_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_query_plan_notice(item: QueryPlanNotice) -> str:
    return classify_measure_snapshot(item.net_exposure())
