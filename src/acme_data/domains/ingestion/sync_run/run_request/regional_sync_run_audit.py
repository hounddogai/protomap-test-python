"""Regional sync run audits: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.forecast.lenient_sync_run_agreement import LenientSyncRunAgreement
from acme_data.domains.ingestion.sync_run.forecast.pending_sync_run_forecast import (
    classify_pending_sync_run_forecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalSyncRunAuditStatus(StrEnum):
    """Where a regional sync run audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalSyncRunAudit:
    """A regional sync run audit. Its code is unique within a tenant."""

    code: str
    title: str
    description: str
    capacity: int
    job_id: str
    expires_at: int
    status: RegionalSyncRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSyncRunAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalSyncRunAuditStatus) -> bool:
        match self.status:
            case RegionalSyncRunAuditStatus.DRAFT:
                return next_ == RegionalSyncRunAuditStatus.PENDING or next_ == RegionalSyncRunAuditStatus.CLOSED
            case RegionalSyncRunAuditStatus.PENDING:
                return next_ == RegionalSyncRunAuditStatus.ACTIVE or next_ == RegionalSyncRunAuditStatus.CLOSED
            case RegionalSyncRunAuditStatus.ACTIVE:
                return next_ == RegionalSyncRunAuditStatus.SUSPENDED or next_ == RegionalSyncRunAuditStatus.CLOSED
            case RegionalSyncRunAuditStatus.SUSPENDED:
                match next_:
                    case RegionalSyncRunAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalSyncRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional sync run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(float(self.capacity) - float(self.expires_at), 2)

    def copy(self) -> RegionalSyncRunAudit:
        return RegionalSyncRunAudit(
            code=self.code,
            title=self.title,
            description=self.description,
            capacity=self.capacity,
            job_id=self.job_id,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_sync_run_audit(code: str, title: str) -> RegionalSyncRunAudit:
    """Starts a regional sync run audit in status draft."""
    return RegionalSyncRunAudit(
        code=code,
        title=title,
        description="",
        capacity=0,
        job_id="",
        expires_at=0,
        status=RegionalSyncRunAuditStatus.DRAFT,
    )


class RegionalSyncRunAuditRule(Protocol):
    """A rule a regional sync run audit must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSyncRunAudit) -> list[str]: ...


@dataclass
class RegionalSyncRunAuditRequiredCodeRule:
    message: str

    def check(self, item: RegionalSyncRunAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSyncRunAuditTitleLengthRule:
    max_length: int

    def check(self, item: RegionalSyncRunAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSyncRunAuditRequiredJobIdRule:
    message: str

    def check(self, item: RegionalSyncRunAudit) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSyncRunAuditAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: RegionalSyncRunAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is too long"]
        return []


@dataclass
class RegionalSyncRunAuditRequiredDescriptionRule:
    message: str

    def check(self, item: RegionalSyncRunAudit) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSyncRunAuditValidator:
    """Runs every rule of a regional sync run audit."""

    rules: list[RegionalSyncRunAuditRule]

    def validate(self, item: RegionalSyncRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalSyncRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSyncRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_sync_run_audit_validator() -> RegionalSyncRunAuditValidator:
    return RegionalSyncRunAuditValidator(
        rules=[RegionalSyncRunAuditRequiredCodeRule(message="regional sync run audit needs this field"), RegionalSyncRunAuditTitleLengthRule(max_length=16), RegionalSyncRunAuditRequiredJobIdRule(message="regional sync run audit needs a value"), RegionalSyncRunAuditAllowedDescriptionRule(allowed=[]), RegionalSyncRunAuditRequiredDescriptionRule(message="regional sync run audit needs an entry")],
    )


class RegionalSyncRunAuditStore(Protocol):
    """Keeps regional sync run audits by code."""

    def find(self, code: str) -> RegionalSyncRunAudit | None: ...

    def save(self, item: RegionalSyncRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSyncRunAudit]: ...


@dataclass
class MemoryRegionalSyncRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSyncRunAudit]
    order: list[str]

    def find(self, code: str) -> RegionalSyncRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSyncRunAudit) -> None:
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

    def list(self) -> list[RegionalSyncRunAudit]:
        out: list[RegionalSyncRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_sync_run_audit_store() -> RegionalSyncRunAuditStore:
    return MemoryRegionalSyncRunAuditStore(items={}, order=[])


@dataclass
class CachedRegionalSyncRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSyncRunAuditStore
    entries: dict[str, RegionalSyncRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSyncRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSyncRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSyncRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSyncRunAudit]:
        return self.inner.list()


def new_cached_regional_sync_run_audit_store(
    inner: MemoryRegionalSyncRunAuditStore,
    ttl: int,
    clock: Clock,
) -> RegionalSyncRunAuditStore:
    return CachedRegionalSyncRunAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSyncRunAuditQuery:
    """Selects regional sync run audits. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSyncRunAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSyncRunAudit]) -> list[RegionalSyncRunAudit]:
        matched: list[RegionalSyncRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_sync_run_audits(
    store: RegionalSyncRunAuditStore,
    query: RegionalSyncRunAuditQuery,
) -> list[RegionalSyncRunAudit]:
    return query.apply(store.list())


class RegionalSyncRunAuditModifier(Protocol):
    """One step of the regional sync run audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSyncRunAudit, value: float) -> float: ...


@dataclass
class RoundingRegionalSyncRunAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSyncRunAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalSyncRunAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalSyncRunAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalSyncRunAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalSyncRunAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalSyncRunAuditExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: RegionalSyncRunAudit, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class PercentRegionalSyncRunAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSyncRunAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSyncRunAuditEngine:
    """Runs the regional sync run audit steps in order and keeps a trace of each."""

    steps: list[RegionalSyncRunAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalSyncRunAudit) -> float:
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

    def evaluate_all(self, items: list[RegionalSyncRunAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_sync_run_audit_engine(flags: Registry) -> RegionalSyncRunAuditEngine:
    return RegionalSyncRunAuditEngine(
        steps=[RoundingRegionalSyncRunAuditAdjuster(step=0.5), FlaggedRegionalSyncRunAuditAdjuster(flags=flags, flag="regional-sync-run-audit-seasonal", percent=-2.8), TieredRegionalSyncRunAuditAdjuster(bounds=[87.0, 842.0, 9092.0, 9156.0], rates=[1.02, 0.95, 1.15, 0.82]), RegionalSyncRunAuditExpiresAtOffsetAdjuster(weight=1.66), PercentRegionalSyncRunAuditAdjuster(percent=6.4)],
        trace=[],
        floor=1.4,
        ceiling=32327.9,
    )


@dataclass
class RegionalSyncRunAuditReport:
    """Totals of regional sync run audits by title."""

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


def build_regional_sync_run_audit_report(
    title: str,
    items: list[RegionalSyncRunAudit],
    clock: Clock,
) -> RegionalSyncRunAuditReport:
    groups: dict[str, list[RegionalSyncRunAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalSyncRunAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RegionalSyncRunAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalSyncRunAuditService:
    """Moves regional sync run audits through their life cycle and keeps a journal of what it did."""

    store: RegionalSyncRunAuditStore
    validator: RegionalSyncRunAuditValidator
    clock: Clock
    journal: list[str]
    engine: RegionalSyncRunAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalSyncRunAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalSyncRunAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional sync run audit {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_regional_sync_run_audit_service(
    store: RegionalSyncRunAuditStore,
    clock: Clock,
    flags: Registry,
) -> RegionalSyncRunAuditService:
    return RegionalSyncRunAuditService(
        store=store,
        validator=default_regional_sync_run_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_sync_run_audit_engine(flags),
    )


def regional_sync_run_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_sync_run_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_regional_sync_run_audit_code(code: str) -> str:
    """Puts a regional sync run audit code in its canonical RSRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRA-"):
        return clean
    return f"RSRA-{clean.replace(' ', '-')}"


def classify_regional_sync_run_audit(score: float) -> str:
    """Names the band a regional sync run audit score falls in."""
    if score < 13.3:
        return "high"
    if score < 53.4:
        return "ok"
    if score < 72.2:
        return "low"
    if score < 78.5:
        return "medium"
    return "minimal"


def summarize_lenient_sync_run_agreements_for_audit(items: list[LenientSyncRunAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_regional_sync_run_audits_from_agreement(
    items: list[LenientSyncRunAgreement],
) -> list[RegionalSyncRunAudit]:
    out: list[RegionalSyncRunAudit] = []
    for item in items:
        derived = new_regional_sync_run_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_regional_sync_run_audit(item: RegionalSyncRunAudit) -> str:
    return classify_pending_sync_run_forecast(item.net_total())
