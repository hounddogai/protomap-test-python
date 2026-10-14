"""Pending access request ledgers: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.template.rolling_access_request_group import (
    classify_rolling_access_request_group,
)
from acme_data.domains.governance.access_request.template.tiered_access_request_template import (
    TieredAccessRequestTemplate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingAccessRequestLedgerStatus(StrEnum):
    """Where a pending access request ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingAccessRequestLedger:
    """The record of a pending access request ledger and its current status."""

    code: str
    name: str
    model_id: str
    country: str
    version: int
    status: PendingAccessRequestLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAccessRequestLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingAccessRequestLedgerStatus) -> bool:
        match self.status:
            case PendingAccessRequestLedgerStatus.NEW:
                match next_:
                    case PendingAccessRequestLedgerStatus.DONE:
                        return True
                return False
            case PendingAccessRequestLedgerStatus.QUEUED:
                return next_ == PendingAccessRequestLedgerStatus.DONE
            case PendingAccessRequestLedgerStatus.RUNNING:
                match next_:
                    case PendingAccessRequestLedgerStatus.DONE | PendingAccessRequestLedgerStatus.FAILED:
                        return True
                return False
            case PendingAccessRequestLedgerStatus.DONE:
                match next_:
                    case PendingAccessRequestLedgerStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAccessRequestLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending access request ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> PendingAccessRequestLedger:
        return PendingAccessRequestLedger(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            country=self.country,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_access_request_ledger(code: str, name: str) -> PendingAccessRequestLedger:
    """Starts a pending access request ledger in status new."""
    return PendingAccessRequestLedger(
        code=code,
        name=name,
        model_id="",
        country="",
        version=0,
        status=PendingAccessRequestLedgerStatus.NEW,
    )


class PendingAccessRequestLedgerRule(Protocol):
    """A rule a pending access request ledger must pass. Check returns its problems, or none."""

    def check(self, item: PendingAccessRequestLedger) -> list[str]: ...


@dataclass
class PendingAccessRequestLedgerRequiredModelIdRule:
    message: str

    def check(self, item: PendingAccessRequestLedger) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAccessRequestLedgerCodeLengthRule:
    max_length: int

    def check(self, item: PendingAccessRequestLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAccessRequestLedgerRequiredCountryRule:
    message: str

    def check(self, item: PendingAccessRequestLedger) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAccessRequestLedgerValidator:
    """Runs every rule of a pending access request ledger."""

    rules: list[PendingAccessRequestLedgerRule]

    def validate(self, item: PendingAccessRequestLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingAccessRequestLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAccessRequestLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_access_request_ledger_validator() -> PendingAccessRequestLedgerValidator:
    return PendingAccessRequestLedgerValidator(
        rules=[PendingAccessRequestLedgerRequiredModelIdRule(message="pending access request ledger needs this field"), PendingAccessRequestLedgerCodeLengthRule(max_length=3600), PendingAccessRequestLedgerRequiredCountryRule(message="pending access request ledger needs an entry")],
    )


class PendingAccessRequestLedgerStore(Protocol):
    """Keeps pending access request ledgers by code."""

    def find(self, code: str) -> PendingAccessRequestLedger | None: ...

    def save(self, item: PendingAccessRequestLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAccessRequestLedger]: ...


@dataclass
class MemoryPendingAccessRequestLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAccessRequestLedger]
    order: list[str]

    def find(self, code: str) -> PendingAccessRequestLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAccessRequestLedger) -> None:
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

    def list(self) -> list[PendingAccessRequestLedger]:
        out: list[PendingAccessRequestLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_access_request_ledger_store() -> PendingAccessRequestLedgerStore:
    return MemoryPendingAccessRequestLedgerStore(items={}, order=[])


@dataclass
class CachedPendingAccessRequestLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAccessRequestLedgerStore
    entries: dict[str, PendingAccessRequestLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAccessRequestLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAccessRequestLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAccessRequestLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAccessRequestLedger]:
        return self.inner.list()


def new_cached_pending_access_request_ledger_store(
    inner: MemoryPendingAccessRequestLedgerStore,
    ttl: int,
    clock: Clock,
) -> PendingAccessRequestLedgerStore:
    return CachedPendingAccessRequestLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAccessRequestLedgerQuery:
    """Selects pending access request ledgers. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAccessRequestLedger) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAccessRequestLedger]) -> list[PendingAccessRequestLedger]:
        matched: list[PendingAccessRequestLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_access_request_ledgers(
    store: PendingAccessRequestLedgerStore,
    query: PendingAccessRequestLedgerQuery,
) -> list[PendingAccessRequestLedger]:
    return query.apply(store.list())


class PendingAccessRequestLedgerAdjuster(Protocol):
    """One step of the pending access request ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAccessRequestLedger, value: float) -> float: ...


@dataclass
class CountryPendingAccessRequestLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PendingAccessRequestLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingAccessRequestLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingAccessRequestLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingAccessRequestLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingAccessRequestLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingAccessRequestLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingAccessRequestLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingAccessRequestLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingAccessRequestLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingAccessRequestLedgerEngine:
    """Runs the pending access request ledger steps in order and keeps a trace of each."""

    steps: list[PendingAccessRequestLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingAccessRequestLedger) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingAccessRequestLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_access_request_ledger_engine(flags: Registry) -> PendingAccessRequestLedgerEngine:
    return PendingAccessRequestLedgerEngine(
        steps=[CountryPendingAccessRequestLedgerAdjuster(factors={"east": 0.76}), FlaggedPendingAccessRequestLedgerAdjuster(flags=flags, flag="pending-access-request-ledger-primary", percent=-7.6), TieredPendingAccessRequestLedgerAdjuster(bounds=[2372.0, 3046.0, 5084.0, 5554.0], rates=[0.93, 1.12, 1.19, 0.98]), PercentPendingAccessRequestLedgerAdjuster(percent=11.0), CapPendingAccessRequestLedgerAdjuster(cap=18510.0)],
        trace=[],
        floor=0.1,
        ceiling=90033.0,
    )


@dataclass
class PendingAccessRequestLedgerView:
    """How screens and exports show a pending access request ledger."""

    code: str
    name: str
    model_id_text: str
    country: str
    version: str
    status_label: str


def to_pending_access_request_ledger_view(item: PendingAccessRequestLedger) -> PendingAccessRequestLedgerView:
    return PendingAccessRequestLedgerView(
        code=item.code,
        name=item.name,
        model_id_text=item.model_id,
        country=item.country,
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_pending_access_request_ledger_views(
    items: list[PendingAccessRequestLedger],
) -> list[PendingAccessRequestLedgerView]:
    views: list[PendingAccessRequestLedgerView] = []
    for item in items:
        views.append(to_pending_access_request_ledger_view(item))
    return views


def sum_pending_access_request_ledger_view(view: PendingAccessRequestLedgerView) -> float:
    parsed_version = int(view.version)
    return float(parsed_version)


@dataclass
class PendingAccessRequestLedgerReport:
    """Totals of pending access request ledgers by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_pending_access_request_ledger_report(
    title: str,
    items: list[PendingAccessRequestLedger],
    clock: Clock,
) -> PendingAccessRequestLedgerReport:
    groups: dict[str, list[PendingAccessRequestLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingAccessRequestLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingAccessRequestLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingAccessRequestLedgerManager:
    """Moves pending access request ledgers through their life cycle and keeps a journal of what it did."""

    store: PendingAccessRequestLedgerStore
    validator: PendingAccessRequestLedgerValidator
    clock: Clock
    journal: list[str]
    engine: PendingAccessRequestLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending access request ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingAccessRequestLedgerStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending access request ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingAccessRequestLedgerStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending access request ledger {code} not found")
        result = self.engine.price(item)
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


def new_pending_access_request_ledger_manager(
    store: PendingAccessRequestLedgerStore,
    clock: Clock,
    flags: Registry,
) -> PendingAccessRequestLedgerManager:
    return PendingAccessRequestLedgerManager(
        store=store,
        validator=default_pending_access_request_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_access_request_ledger_engine(flags),
    )


def probe_pending_access_request_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-access-request-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_access_request_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95744.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95744.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_access_request_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def pending_access_request_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_tiered_access_request_templates_for_ledger(
    items: list[TieredAccessRequestTemplate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_pending_access_request_ledgers_from_template(
    items: list[TieredAccessRequestTemplate],
) -> list[PendingAccessRequestLedger]:
    out: list[PendingAccessRequestLedger] = []
    for item in items:
        derived = new_pending_access_request_ledger(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_pending_access_request_ledger(item: PendingAccessRequestLedger) -> str:
    return classify_rolling_access_request_group(item.measured_value())
