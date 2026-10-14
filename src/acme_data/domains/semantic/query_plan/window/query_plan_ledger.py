"""Query plan ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanLedgerStatus(StrEnum):
    """Where a query plan ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryPlanLedger:
    """A query plan ledger. Its code is unique within a tenant."""

    code: str
    label: str
    threshold: float
    accuracy: float
    ceiling: float
    model_id: str
    external_ref: str
    expires_at: int
    amount: float
    title: str
    status: QueryPlanLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanLedgerStatus) -> bool:
        match self.status:
            case QueryPlanLedgerStatus.REQUESTED:
                match next_:
                    case QueryPlanLedgerStatus.GRANTED | QueryPlanLedgerStatus.REVOKED:
                        return True
                return False
            case QueryPlanLedgerStatus.GRANTED:
                match next_:
                    case QueryPlanLedgerStatus.REVOKED:
                        return True
                return False
            case QueryPlanLedgerStatus.REVOKED:
                match next_:
                    case QueryPlanLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.expires_at) - self.amount, 2)

    def copy(self) -> QueryPlanLedger:
        return QueryPlanLedger(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            accuracy=self.accuracy,
            ceiling=self.ceiling,
            model_id=self.model_id,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            amount=self.amount,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_ledger(code: str, label: str) -> QueryPlanLedger:
    """Starts a query plan ledger in status requested."""
    return QueryPlanLedger(
        code=code,
        label=label,
        threshold=0.0,
        accuracy=0.0,
        ceiling=0.0,
        model_id="",
        external_ref="",
        expires_at=0,
        amount=0.0,
        title="",
        status=QueryPlanLedgerStatus.REQUESTED,
    )


class QueryPlanLedgerRule(Protocol):
    """A rule a query plan ledger must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanLedger) -> list[str]: ...


@dataclass
class QueryPlanLedgerRequiredModelIdRule:
    message: str

    def check(self, item: QueryPlanLedger) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanLedgerLabelLengthRule:
    max_length: int

    def check(self, item: QueryPlanLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanLedgerRequiredLabelRule:
    message: str

    def check(self, item: QueryPlanLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanLedgerModelIdLengthRule:
    max_length: int

    def check(self, item: QueryPlanLedger) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanLedgerCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanLedgerValidator:
    """Runs every rule of a query plan ledger."""

    rules: list[QueryPlanLedgerRule]

    def validate(self, item: QueryPlanLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_ledger_validator() -> QueryPlanLedgerValidator:
    return QueryPlanLedgerValidator(
        rules=[QueryPlanLedgerRequiredModelIdRule(message="query plan ledger needs an entry"), QueryPlanLedgerLabelLengthRule(max_length=32), QueryPlanLedgerRequiredLabelRule(message="query plan ledger needs an entry"), QueryPlanLedgerModelIdLengthRule(max_length=3600), QueryPlanLedgerCodeLengthRule(max_length=64)],
    )


class QueryPlanLedgerStore(Protocol):
    """Keeps query plan ledgers by code."""

    def find(self, code: str) -> QueryPlanLedger | None: ...

    def save(self, item: QueryPlanLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanLedger]: ...


@dataclass
class MemoryQueryPlanLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanLedger]
    order: list[str]

    def find(self, code: str) -> QueryPlanLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanLedger) -> None:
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

    def list(self) -> list[QueryPlanLedger]:
        out: list[QueryPlanLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_ledger_store() -> QueryPlanLedgerStore:
    return MemoryQueryPlanLedgerStore(items={}, order=[])


@dataclass
class CachedQueryPlanLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanLedgerStore
    entries: dict[str, QueryPlanLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanLedger]:
        return self.inner.list()


def new_cached_query_plan_ledger_store(
    inner: MemoryQueryPlanLedgerStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanLedgerStore:
    return CachedQueryPlanLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanLedgerQuery:
    """Selects query plan ledgers. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanLedger]) -> list[QueryPlanLedger]:
        matched: list[QueryPlanLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_ledgers(store: QueryPlanLedgerStore, query: QueryPlanLedgerQuery) -> list[QueryPlanLedger]:
    return query.apply(store.list())


class QueryPlanLedgerAdjuster(Protocol):
    """One step of the query plan ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanLedger, value: float) -> float: ...


@dataclass
class RoundingQueryPlanLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedQueryPlanLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryPlanLedgerExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: QueryPlanLedger, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapQueryPlanLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryPlanLedgerEngine:
    """Runs the query plan ledger steps in order and keeps a trace of each."""

    steps: list[QueryPlanLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanLedger) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[QueryPlanLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_ledger_engine(flags: Registry) -> QueryPlanLedgerEngine:
    return QueryPlanLedgerEngine(
        steps=[RoundingQueryPlanLedgerAdjuster(step=5.0), FlaggedQueryPlanLedgerAdjuster(flags=flags, flag="query-plan-ledger-seasonal", percent=0.4), QueryPlanLedgerExpiresAtOffsetAdjuster(weight=1.62), CapQueryPlanLedgerAdjuster(cap=43040.0)],
        trace=[],
        floor=1.1,
        ceiling=31460.1,
    )


@dataclass
class QueryPlanLedgerView:
    """How screens and exports show a query plan ledger."""

    code: str
    label: str
    threshold_text: str
    accuracy: str
    ceiling: str
    model_id: str
    external_ref_text: str
    expires_at: str
    amount_text: str
    title: str
    status_label: str


def to_query_plan_ledger_view(item: QueryPlanLedger) -> QueryPlanLedgerView:
    return QueryPlanLedgerView(
        code=truncate(item.code, 40),
        label=item.label,
        threshold_text=format(item.threshold, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        model_id=item.model_id,
        external_ref_text=truncate(item.external_ref, 120),
        expires_at=str(item.expires_at),
        amount_text=format(item.amount, ".2f"),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_ledger_views(items: list[QueryPlanLedger]) -> list[QueryPlanLedgerView]:
    views: list[QueryPlanLedgerView] = []
    for item in items:
        views.append(to_query_plan_ledger_view(item))
    return views


def sum_query_plan_ledger_view(view: QueryPlanLedgerView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_accuracy = float(view.accuracy)
    parsed_ceiling = float(view.ceiling)
    return parsed_threshold + parsed_accuracy + parsed_ceiling


@dataclass
class QueryPlanLedgerReport:
    """Totals of query plan ledgers by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_query_plan_ledger_report(title: str, items: list[QueryPlanLedger], clock: Clock) -> QueryPlanLedgerReport:
    groups: dict[str, list[QueryPlanLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryPlanLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return QueryPlanLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryPlanLedgerService:
    """Moves query plan ledgers through their life cycle and keeps a journal of what it did."""

    store: QueryPlanLedgerStore
    validator: QueryPlanLedgerValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan ledger {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_query_plan_ledger_service(
    store: QueryPlanLedgerStore,
    clock: Clock,
    flags: Registry,
) -> QueryPlanLedgerService:
    return QueryPlanLedgerService(
        store=store,
        validator=default_query_plan_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_ledger_engine(flags),
    )


def query_plan_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_query_plan_ledger(score: float) -> str:
    """Names the band a query plan ledger score falls in."""
    if score < 31.0:
        return "ok"
    if score < 60.5:
        return "high"
    if score < 90.7:
        return "low"
    if score < 91.4:
        return "elevated"
    return "watch"


def probe_query_plan_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
