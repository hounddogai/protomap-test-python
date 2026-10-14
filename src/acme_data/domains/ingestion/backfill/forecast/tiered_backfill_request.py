"""Tiered backfill requests: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredBackfillRequestStatus(StrEnum):
    """Where a tiered backfill request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredBackfillRequest:
    """The record of a tiered backfill request and its current status."""

    code: str
    name: str
    attempts: int
    dataset_id: str
    rate: float
    drift: float
    ceiling: float
    job_id: str
    sample_rate: float
    checksum: str
    description: str
    status: TieredBackfillRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBackfillRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredBackfillRequestStatus) -> bool:
        match self.status:
            case TieredBackfillRequestStatus.PROPOSED:
                return next_ == TieredBackfillRequestStatus.APPROVED
            case TieredBackfillRequestStatus.APPROVED:
                match next_:
                    case TieredBackfillRequestStatus.REJECTED | TieredBackfillRequestStatus.WITHDRAWN:
                        return True
                return False
            case TieredBackfillRequestStatus.REJECTED:
                match next_:
                    case TieredBackfillRequestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TieredBackfillRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered backfill request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.drift + self.sample_rate, 2)

    def copy(self) -> TieredBackfillRequest:
        return TieredBackfillRequest(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            dataset_id=self.dataset_id,
            rate=self.rate,
            drift=self.drift,
            ceiling=self.ceiling,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            checksum=self.checksum,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_backfill_request(code: str, name: str) -> TieredBackfillRequest:
    """Starts a tiered backfill request in status proposed."""
    return TieredBackfillRequest(
        code=code,
        name=name,
        attempts=0,
        dataset_id="",
        rate=0.0,
        drift=0.0,
        ceiling=0.0,
        job_id="",
        sample_rate=0.0,
        checksum="",
        description="",
        status=TieredBackfillRequestStatus.PROPOSED,
    )


class TieredBackfillRequestRule(Protocol):
    """A rule a tiered backfill request must pass. Check returns its problems, or none."""

    def check(self, item: TieredBackfillRequest) -> list[str]: ...


@dataclass
class TieredBackfillRequestDatasetIdLengthRule:
    max_length: int

    def check(self, item: TieredBackfillRequest) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBackfillRequestRequiredDatasetIdRule:
    message: str

    def check(self, item: TieredBackfillRequest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBackfillRequestRequiredJobIdRule:
    message: str

    def check(self, item: TieredBackfillRequest) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBackfillRequestValidator:
    """Runs every rule of a tiered backfill request."""

    rules: list[TieredBackfillRequestRule]

    def validate(self, item: TieredBackfillRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredBackfillRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBackfillRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_backfill_request_validator() -> TieredBackfillRequestValidator:
    return TieredBackfillRequestValidator(
        rules=[TieredBackfillRequestDatasetIdLengthRule(max_length=3600), TieredBackfillRequestRequiredDatasetIdRule(message="tiered backfill request needs an entry"), TieredBackfillRequestRequiredJobIdRule(message="tiered backfill request needs a value")],
    )


class TieredBackfillRequestStore(Protocol):
    """Keeps tiered backfill requests by code."""

    def find(self, code: str) -> TieredBackfillRequest | None: ...

    def save(self, item: TieredBackfillRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBackfillRequest]: ...


@dataclass
class MemoryTieredBackfillRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBackfillRequest]
    order: list[str]

    def find(self, code: str) -> TieredBackfillRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBackfillRequest) -> None:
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

    def list(self) -> list[TieredBackfillRequest]:
        out: list[TieredBackfillRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_backfill_request_store() -> TieredBackfillRequestStore:
    return MemoryTieredBackfillRequestStore(items={}, order=[])


@dataclass
class CachedTieredBackfillRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBackfillRequestStore
    entries: dict[str, TieredBackfillRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBackfillRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBackfillRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBackfillRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBackfillRequest]:
        return self.inner.list()


def new_cached_tiered_backfill_request_store(
    inner: MemoryTieredBackfillRequestStore,
    ttl: int,
    clock: Clock,
) -> TieredBackfillRequestStore:
    return CachedTieredBackfillRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredBackfillRequestQuery:
    """Selects tiered backfill requests. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBackfillRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBackfillRequest]) -> list[TieredBackfillRequest]:
        matched: list[TieredBackfillRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_backfill_requests(
    store: TieredBackfillRequestStore,
    query: TieredBackfillRequestQuery,
) -> list[TieredBackfillRequest]:
    return query.apply(store.list())


class TieredBackfillRequestFactor(Protocol):
    """One step of the tiered backfill request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredBackfillRequest, value: float) -> float: ...


@dataclass
class NameTieredBackfillRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TieredBackfillRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredBackfillRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredBackfillRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedTieredBackfillRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredBackfillRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBackfillRequestEngine:
    """Runs the tiered backfill request steps in order and keeps a trace of each."""

    steps: list[TieredBackfillRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredBackfillRequest) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredBackfillRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_backfill_request_engine(flags: Registry) -> TieredBackfillRequestEngine:
    return TieredBackfillRequestEngine(
        steps=[NameTieredBackfillRequestAdjuster(factors={"retail": 1.11}), CapTieredBackfillRequestAdjuster(cap=4038.0), FlaggedTieredBackfillRequestAdjuster(flags=flags, flag="tiered-backfill-request-strict", percent=-6.7)],
        trace=[],
        floor=3.6,
        ceiling=4141.2,
    )


@dataclass
class TieredBackfillRequestReport:
    """Totals of tiered backfill requests by name."""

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


def build_tiered_backfill_request_report(
    title: str,
    items: list[TieredBackfillRequest],
    clock: Clock,
) -> TieredBackfillRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredBackfillRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_backfill_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_tiered_backfill_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-backfill-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_backfill_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21770.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21770.0:
            break
        spent += amount
        accepted += 1
    return accepted
