"""Certification ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationLedgerStatus(StrEnum):
    """Where a certification ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CertificationLedger:
    """The record of a certification ledger and its current status."""

    code: str
    title: str
    watermark: int
    approved: bool
    schema_version: int
    discount: float
    ratio: float
    rate: float
    reviewer: str
    status: CertificationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CertificationLedgerStatus) -> bool:
        match self.status:
            case CertificationLedgerStatus.DRAFT:
                return next_ == CertificationLedgerStatus.CLOSED
            case CertificationLedgerStatus.PENDING:
                return next_ == CertificationLedgerStatus.SUSPENDED or next_ == CertificationLedgerStatus.CLOSED
            case CertificationLedgerStatus.ACTIVE:
                return next_ == CertificationLedgerStatus.SUSPENDED or next_ == CertificationLedgerStatus.CLOSED
            case CertificationLedgerStatus.SUSPENDED:
                return next_ == CertificationLedgerStatus.CLOSED
        return False

    def move_to(self, next_: CertificationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'certification ledger'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.watermark) + float(self.schema_version), 2)

    def copy(self) -> CertificationLedger:
        return CertificationLedger(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            approved=self.approved,
            schema_version=self.schema_version,
            discount=self.discount,
            ratio=self.ratio,
            rate=self.rate,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_certification_ledger(code: str, title: str) -> CertificationLedger:
    """Starts a certification ledger in status draft."""
    return CertificationLedger(
        code=code,
        title=title,
        watermark=0,
        approved=False,
        schema_version=0,
        discount=0.0,
        ratio=0.0,
        rate=0.0,
        reviewer="",
        status=CertificationLedgerStatus.DRAFT,
    )


class CertificationLedgerRule(Protocol):
    """A rule a certification ledger must pass. Check returns its problems, or none."""

    def check(self, item: CertificationLedger) -> list[str]: ...


@dataclass
class CertificationLedgerRequiredTitleRule:
    message: str

    def check(self, item: CertificationLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationLedgerSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CertificationLedger) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CertificationLedgerRequiredCodeRule:
    message: str

    def check(self, item: CertificationLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationLedgerRatioRangeRule:
    min: float
    max: float

    def check(self, item: CertificationLedger) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationLedgerValidator:
    """Runs every rule of a certification ledger."""

    rules: list[CertificationLedgerRule]

    def validate(self, item: CertificationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_ledger_validator() -> CertificationLedgerValidator:
    return CertificationLedgerValidator(
        rules=[CertificationLedgerRequiredTitleRule(message="certification ledger needs a value"), CertificationLedgerSchemaVersionRangeRule(min=120, max=86400), CertificationLedgerRequiredCodeRule(message="certification ledger needs a value"), CertificationLedgerRatioRangeRule(min=5.1, max=93.7)],
    )


class CertificationLedgerStore(Protocol):
    """Keeps certification ledgers by code."""

    def find(self, code: str) -> CertificationLedger | None: ...

    def save(self, item: CertificationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationLedger]: ...


@dataclass
class MemoryCertificationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationLedger]
    order: list[str]

    def find(self, code: str) -> CertificationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationLedger) -> None:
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

    def list(self) -> list[CertificationLedger]:
        out: list[CertificationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_ledger_store() -> CertificationLedgerStore:
    return MemoryCertificationLedgerStore(items={}, order=[])


@dataclass
class CachedCertificationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationLedgerStore
    entries: dict[str, CertificationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationLedger]:
        return self.inner.list()


def new_cached_certification_ledger_store(
    inner: MemoryCertificationLedgerStore,
    ttl: int,
    clock: Clock,
) -> CertificationLedgerStore:
    return CachedCertificationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationLedgerQuery:
    """Selects certification ledgers. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationLedger]) -> list[CertificationLedger]:
        matched: list[CertificationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_ledgers(
    store: CertificationLedgerStore,
    query: CertificationLedgerQuery,
) -> list[CertificationLedger]:
    return query.apply(store.list())


class CertificationLedgerAdjuster(Protocol):
    """One step of the certification ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationLedger, value: float) -> float: ...


@dataclass
class PercentCertificationLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCertificationLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCertificationLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationLedgerEngine:
    """Runs the certification ledger steps in order and keeps a trace of each."""

    steps: list[CertificationLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationLedger) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[CertificationLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_ledger_engine(flags: Registry) -> CertificationLedgerEngine:
    return CertificationLedgerEngine(
        steps=[PercentCertificationLedgerAdjuster(percent=17.4), CapCertificationLedgerAdjuster(cap=14811.0), FlaggedCertificationLedgerAdjuster(flags=flags, flag="certification-ledger-manual", percent=-4.6)],
        trace=[],
        floor=0.5,
        ceiling=97218.7,
    )


@dataclass
class CertificationLedgerReport:
    """Totals of certification ledgers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_certification_ledger_report(
    title: str,
    items: list[CertificationLedger],
    clock: Clock,
) -> CertificationLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return CertificationLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationLedgerDesk:
    """Moves certification ledgers through their life cycle and keeps a journal of what it did."""

    store: CertificationLedgerStore
    validator: CertificationLedgerValidator
    clock: Clock
    journal: list[str]
    engine: CertificationLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_certification_ledger_desk(
    store: CertificationLedgerStore,
    clock: Clock,
    flags: Registry,
) -> CertificationLedgerDesk:
    return CertificationLedgerDesk(
        store=store,
        validator=default_certification_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_ledger_engine(flags),
    )


def probe_certification_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_certification_ledger(score: float) -> str:
    """Names the band a certification ledger score falls in."""
    if score < 36.6:
        return "elevated"
    if score < 47.0:
        return "ok"
    if score < 50.4:
        return "minimal"
    return "high"
