"""Purpose audits: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeAuditStatus(StrEnum):
    """Where a purpose audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PurposeAudit:
    """A purpose audit as the purpose team keeps it."""

    code: str
    title: str
    amount: float
    ends_at: int
    job_id: str
    retries: int
    status: PurposeAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PurposeAuditStatus) -> bool:
        match self.status:
            case PurposeAuditStatus.PLANNED:
                match next_:
                    case PurposeAuditStatus.SCHEDULED:
                        return True
                return False
            case PurposeAuditStatus.SCHEDULED:
                return next_ == PurposeAuditStatus.CANCELLED
            case PurposeAuditStatus.IN_PROGRESS:
                return next_ == PurposeAuditStatus.COMPLETED or next_ == PurposeAuditStatus.CANCELLED
            case PurposeAuditStatus.COMPLETED:
                match next_:
                    case PurposeAuditStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.ends_at) - float(self.retries), 2)

    def copy(self) -> PurposeAudit:
        return PurposeAudit(
            code=self.code,
            title=self.title,
            amount=self.amount,
            ends_at=self.ends_at,
            job_id=self.job_id,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_audit(code: str, title: str) -> PurposeAudit:
    """Starts a purpose audit in status planned."""
    return PurposeAudit(
        code=code,
        title=title,
        amount=0.0,
        ends_at=0,
        job_id="",
        retries=0,
        status=PurposeAuditStatus.PLANNED,
    )


class PurposeAuditRule(Protocol):
    """A rule a purpose audit must pass. Check returns its problems, or none."""

    def check(self, item: PurposeAudit) -> list[str]: ...


@dataclass
class PurposeAuditRequiredCodeRule:
    message: str

    def check(self, item: PurposeAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeAuditJobIdLengthRule:
    max_length: int

    def check(self, item: PurposeAudit) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PurposeAudit) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class PurposeAuditRequiredJobIdRule:
    message: str

    def check(self, item: PurposeAudit) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeAuditCodeLengthRule:
    max_length: int

    def check(self, item: PurposeAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAuditValidator:
    """Runs every rule of a purpose audit."""

    rules: list[PurposeAuditRule]

    def validate(self, item: PurposeAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_audit_validator() -> PurposeAuditValidator:
    return PurposeAuditValidator(
        rules=[PurposeAuditRequiredCodeRule(message="purpose audit needs this field"), PurposeAuditJobIdLengthRule(max_length=32), PurposeAuditRetriesRangeRule(min=32, max=32), PurposeAuditRequiredJobIdRule(message="purpose audit needs this field"), PurposeAuditCodeLengthRule(max_length=86400)],
    )


class PurposeAuditStore(Protocol):
    """Keeps purpose audits by code."""

    def find(self, code: str) -> PurposeAudit | None: ...

    def save(self, item: PurposeAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeAudit]: ...


@dataclass
class MemoryPurposeAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeAudit]
    order: list[str]

    def find(self, code: str) -> PurposeAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeAudit) -> None:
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

    def list(self) -> list[PurposeAudit]:
        out: list[PurposeAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_audit_store() -> PurposeAuditStore:
    return MemoryPurposeAuditStore(items={}, order=[])


@dataclass
class CachedPurposeAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeAuditStore
    entries: dict[str, PurposeAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeAudit]:
        return self.inner.list()


def new_cached_purpose_audit_store(inner: MemoryPurposeAuditStore, ttl: int, clock: Clock) -> PurposeAuditStore:
    return CachedPurposeAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeAuditQuery:
    """Selects purpose audits. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeAudit]) -> list[PurposeAudit]:
        matched: list[PurposeAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_audits(store: PurposeAuditStore, query: PurposeAuditQuery) -> list[PurposeAudit]:
    return query.apply(store.list())


class PurposeAuditAdjuster(Protocol):
    """One step of the purpose audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeAudit, value: float) -> float: ...


@dataclass
class CapPurposeAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPurposeAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPurposeAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PurposeAuditEngine:
    """Runs the purpose audit steps in order and keeps a trace of each."""

    steps: list[PurposeAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposeAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_audit_engine() -> PurposeAuditEngine:
    return PurposeAuditEngine(
        steps=[CapPurposeAuditAdjuster(cap=20432.0), PercentPurposeAuditAdjuster(percent=12.2), TieredPurposeAuditAdjuster(bounds=[950.0, 1634.0, 4968.0, 9425.0], rates=[1.17, 0.83, 0.95, 1.1])],
        trace=[],
        floor=0.1,
        ceiling=67801.4,
    )


@dataclass
class PurposeAuditView:
    """How screens and exports show a purpose audit."""

    code: str
    title: str
    amount_text: str
    ends_at: str
    job_id: str
    retries: str
    status_label: str


def to_purpose_audit_view(item: PurposeAudit) -> PurposeAuditView:
    return PurposeAuditView(
        code=item.code,
        title=item.title,
        amount_text=format(item.amount, ".2f"),
        ends_at=str(item.ends_at),
        job_id=item.job_id,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_audit_views(items: list[PurposeAudit]) -> list[PurposeAuditView]:
    views: list[PurposeAuditView] = []
    for item in items:
        views.append(to_purpose_audit_view(item))
    return views


def sum_purpose_audit_view(view: PurposeAuditView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_ends_at = int(view.ends_at)
    parsed_retries = int(view.retries)
    return parsed_amount + float(parsed_ends_at) + float(parsed_retries)


@dataclass
class PurposeAuditReport:
    """Totals of purpose audits by title."""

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


def build_purpose_audit_report(title: str, items: list[PurposeAudit], clock: Clock) -> PurposeAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PurposeAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def purpose_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def purpose_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_purpose_audit(score: float) -> str:
    """Names the band a purpose audit score falls in."""
    if score < 30.1:
        return "high"
    if score < 58.4:
        return "critical"
    return "ok"


def probe_purpose_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
