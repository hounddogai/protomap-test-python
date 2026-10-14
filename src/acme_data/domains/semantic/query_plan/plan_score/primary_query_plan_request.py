"""Primary query plan requests: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.override_item.join_path_forecast import JoinPathForecast
from acme_data.domains.semantic.join_path.override_item.join_path_override import join_path_override_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQueryPlanRequestStatus(StrEnum):
    """Where a primary query plan request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryQueryPlanRequest:
    """The record of a primary query plan request and its current status."""

    code: str
    label: str
    job_id: str
    row_count: int
    attempts: int
    partition: str
    cost: float
    archived: bool
    pinned: bool
    quantity: int
    ceiling: float
    status: PrimaryQueryPlanRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryPlanRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryPlanRequestStatus) -> bool:
        match self.status:
            case PrimaryQueryPlanRequestStatus.DRAFT:
                match next_:
                    case PrimaryQueryPlanRequestStatus.SUSPENDED:
                        return True
                return False
            case PrimaryQueryPlanRequestStatus.PENDING:
                match next_:
                    case PrimaryQueryPlanRequestStatus.SUSPENDED | PrimaryQueryPlanRequestStatus.CLOSED:
                        return True
                return False
            case PrimaryQueryPlanRequestStatus.ACTIVE:
                match next_:
                    case PrimaryQueryPlanRequestStatus.SUSPENDED:
                        return True
                return False
            case PrimaryQueryPlanRequestStatus.SUSPENDED:
                return next_ == PrimaryQueryPlanRequestStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryQueryPlanRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query plan request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary query plan request'} {self.code}"

    def net_total(self) -> float:
        return round(self.ceiling + float(self.row_count), 2)

    def copy(self) -> PrimaryQueryPlanRequest:
        return PrimaryQueryPlanRequest(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            row_count=self.row_count,
            attempts=self.attempts,
            partition=self.partition,
            cost=self.cost,
            archived=self.archived,
            pinned=self.pinned,
            quantity=self.quantity,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_query_plan_request(code: str, label: str) -> PrimaryQueryPlanRequest:
    """Starts a primary query plan request in status draft."""
    return PrimaryQueryPlanRequest(
        code=code,
        label=label,
        job_id="",
        row_count=0,
        attempts=0,
        partition="",
        cost=0.0,
        archived=False,
        pinned=False,
        quantity=0,
        ceiling=0.0,
        status=PrimaryQueryPlanRequestStatus.DRAFT,
    )


class PrimaryQueryPlanRequestRule(Protocol):
    """A rule a primary query plan request must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryPlanRequest) -> list[str]: ...


@dataclass
class PrimaryQueryPlanRequestAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: PrimaryQueryPlanRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is too long"]
        return []


@dataclass
class PrimaryQueryPlanRequestJobIdLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryPlanRequest) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryPlanRequestPartitionLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryPlanRequest) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryPlanRequestLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryPlanRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryPlanRequestRequiredCodeRule:
    message: str

    def check(self, item: PrimaryQueryPlanRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryPlanRequestValidator:
    """Runs every rule of a primary query plan request."""

    rules: list[PrimaryQueryPlanRequestRule]

    def validate(self, item: PrimaryQueryPlanRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryPlanRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryPlanRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_plan_request_validator() -> PrimaryQueryPlanRequestValidator:
    return PrimaryQueryPlanRequestValidator(
        rules=[PrimaryQueryPlanRequestAllowedPartitionRule(allowed=[]), PrimaryQueryPlanRequestJobIdLengthRule(max_length=64), PrimaryQueryPlanRequestPartitionLengthRule(max_length=1000), PrimaryQueryPlanRequestLabelLengthRule(max_length=80), PrimaryQueryPlanRequestRequiredCodeRule(message="primary query plan request needs this field")],
    )


class PrimaryQueryPlanRequestStore(Protocol):
    """Keeps primary query plan requests by code."""

    def find(self, code: str) -> PrimaryQueryPlanRequest | None: ...

    def save(self, item: PrimaryQueryPlanRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQueryPlanRequest]: ...


@dataclass
class MemoryPrimaryQueryPlanRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQueryPlanRequest]
    order: list[str]

    def find(self, code: str) -> PrimaryQueryPlanRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQueryPlanRequest) -> None:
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

    def list(self) -> list[PrimaryQueryPlanRequest]:
        out: list[PrimaryQueryPlanRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_query_plan_request_store() -> PrimaryQueryPlanRequestStore:
    return MemoryPrimaryQueryPlanRequestStore(items={}, order=[])


@dataclass
class CachedPrimaryQueryPlanRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQueryPlanRequestStore
    entries: dict[str, PrimaryQueryPlanRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQueryPlanRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQueryPlanRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQueryPlanRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQueryPlanRequest]:
        return self.inner.list()


def new_cached_primary_query_plan_request_store(
    inner: MemoryPrimaryQueryPlanRequestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQueryPlanRequestStore:
    return CachedPrimaryQueryPlanRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQueryPlanRequestQuery:
    """Selects primary query plan requests. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQueryPlanRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQueryPlanRequest]) -> list[PrimaryQueryPlanRequest]:
        matched: list[PrimaryQueryPlanRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_query_plan_requests(
    store: PrimaryQueryPlanRequestStore,
    query: PrimaryQueryPlanRequestQuery,
) -> list[PrimaryQueryPlanRequest]:
    return query.apply(store.list())


class PrimaryQueryPlanRequestStep(Protocol):
    """One step of the primary query plan request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQueryPlanRequest, value: float) -> float: ...


@dataclass
class FlaggedPrimaryQueryPlanRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryQueryPlanRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryQueryPlanRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryQueryPlanRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryQueryPlanRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryQueryPlanRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelPrimaryQueryPlanRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryQueryPlanRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryQueryPlanRequestEngine:
    """Runs the primary query plan request steps in order and keeps a trace of each."""

    steps: list[PrimaryQueryPlanRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryQueryPlanRequest) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PrimaryQueryPlanRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_query_plan_request_engine(flags: Registry) -> PrimaryQueryPlanRequestEngine:
    return PrimaryQueryPlanRequestEngine(
        steps=[FlaggedPrimaryQueryPlanRequestAdjuster(flags=flags, flag="primary-query-plan-request-strict", percent=-9.2), CapPrimaryQueryPlanRequestAdjuster(cap=2464.0), RoundingPrimaryQueryPlanRequestAdjuster(step=0.5), LabelPrimaryQueryPlanRequestAdjuster(factors={"online": 0.88, "north": 1.34})],
        trace=[],
        floor=4.6,
        ceiling=12515.7,
    )


@dataclass
class PrimaryQueryPlanRequestReport:
    """Totals of primary query plan requests by label."""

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


def build_primary_query_plan_request_report(
    title: str,
    items: list[PrimaryQueryPlanRequest],
    clock: Clock,
) -> PrimaryQueryPlanRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryQueryPlanRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryQueryPlanRequestDesk:
    """Moves primary query plan requests through their life cycle and keeps a journal of what it did."""

    store: PrimaryQueryPlanRequestStore
    validator: PrimaryQueryPlanRequestValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryQueryPlanRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query plan request {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryQueryPlanRequestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query plan request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryQueryPlanRequestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query plan request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_primary_query_plan_request_desk(
    store: PrimaryQueryPlanRequestStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryQueryPlanRequestDesk:
    return PrimaryQueryPlanRequestDesk(
        store=store,
        validator=default_primary_query_plan_request_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_query_plan_request_engine(flags),
    )


def primary_query_plan_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69167.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69167.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_query_plan_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_primary_query_plan_request_code(code: str) -> str:
    """Puts a primary query plan request code in its canonical PQPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PQPR-"):
        return clean
    return f"PQPR-{clean.replace(' ', '-')}"


def summarize_join_path_forecasts_for_request(items: list[JoinPathForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_primary_query_plan_requests_from_forecast(
    items: list[JoinPathForecast],
) -> list[PrimaryQueryPlanRequest]:
    out: list[PrimaryQueryPlanRequest] = []
    for item in items:
        derived = new_primary_query_plan_request(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_primary_query_plan_request(item: PrimaryQueryPlanRequest) -> str:
    return join_path_override_bucket(item.net_total())
