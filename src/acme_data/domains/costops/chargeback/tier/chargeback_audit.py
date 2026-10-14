"""Chargeback audits: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class ChargebackAuditStatus(StrEnum):
    """Where a chargeback audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ChargebackAudit:
    """One chargeback audit, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    archived: bool
    job_id: str
    phone: str
    minimum: float
    attempts: int
    reviewer: str
    status: ChargebackAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ChargebackAuditStatus) -> bool:
        match self.status:
            case ChargebackAuditStatus.IDLE:
                return next_ == ChargebackAuditStatus.DRAINING
            case ChargebackAuditStatus.WARMING:
                match next_:
                    case ChargebackAuditStatus.DRAINING:
                        return True
                return False
            case ChargebackAuditStatus.READY:
                return next_ == ChargebackAuditStatus.DRAINING or next_ == ChargebackAuditStatus.STOPPED
            case ChargebackAuditStatus.DRAINING:
                return next_ == ChargebackAuditStatus.STOPPED
        return False

    def move_to(self, next_: ChargebackAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.attempts) * self.minimum, 2)

    def copy(self) -> ChargebackAudit:
        return ChargebackAudit(
            code=self.code,
            name=self.name,
            category=self.category,
            archived=self.archived,
            job_id=self.job_id,
            phone=self.phone,
            minimum=self.minimum,
            attempts=self.attempts,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_chargeback_audit(code: str, name: str) -> ChargebackAudit:
    """Starts a chargeback audit in status idle."""
    return ChargebackAudit(
        code=code,
        name=name,
        category="",
        archived=False,
        job_id="",
        phone="",
        minimum=0.0,
        attempts=0,
        reviewer="",
        status=ChargebackAuditStatus.IDLE,
    )


class ChargebackAuditRule(Protocol):
    """A rule a chargeback audit must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackAudit) -> list[str]: ...


@dataclass
class ChargebackAuditRequiredJobIdRule:
    message: str

    def check(self, item: ChargebackAudit) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackAuditAllowedNameRule:
    allowed: list[str]

    def check(self, item: ChargebackAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class ChargebackAuditRequiredCategoryRule:
    message: str

    def check(self, item: ChargebackAudit) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackAuditAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackAudit) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackAuditValidator:
    """Runs every rule of a chargeback audit."""

    rules: list[ChargebackAuditRule]

    def validate(self, item: ChargebackAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_audit_validator() -> ChargebackAuditValidator:
    return ChargebackAuditValidator(
        rules=[ChargebackAuditRequiredJobIdRule(message="chargeback audit needs an entry"), ChargebackAuditAllowedNameRule(allowed=[]), ChargebackAuditRequiredCategoryRule(message="chargeback audit needs this field"), ChargebackAuditAttemptsRangeRule(min=255, max=3600)],
    )


class ChargebackAuditStore(Protocol):
    """Keeps chargeback audits by code."""

    def find(self, code: str) -> ChargebackAudit | None: ...

    def save(self, item: ChargebackAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackAudit]: ...


@dataclass
class MemoryChargebackAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackAudit]
    order: list[str]

    def find(self, code: str) -> ChargebackAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackAudit) -> None:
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

    def list(self) -> list[ChargebackAudit]:
        out: list[ChargebackAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_audit_store() -> ChargebackAuditStore:
    return MemoryChargebackAuditStore(items={}, order=[])


@dataclass
class CachedChargebackAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackAuditStore
    entries: dict[str, ChargebackAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackAudit]:
        return self.inner.list()


def new_cached_chargeback_audit_store(
    inner: MemoryChargebackAuditStore,
    ttl: int,
    clock: Clock,
) -> ChargebackAuditStore:
    return CachedChargebackAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackAuditQuery:
    """Selects chargeback audits. Empty fields match all."""

    category: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackAudit) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackAudit]) -> list[ChargebackAudit]:
        matched: list[ChargebackAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_audits(store: ChargebackAuditStore, query: ChargebackAuditQuery) -> list[ChargebackAudit]:
    return query.apply(store.list())


class ChargebackAuditStep(Protocol):
    """One step of the chargeback audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackAudit, value: float) -> float: ...


@dataclass
class ChargebackAuditAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ChargebackAudit, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class FlaggedChargebackAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChargebackAuditEngine:
    """Runs the chargeback audit steps in order and keeps a trace of each."""

    steps: list[ChargebackAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_audit_engine(flags: Registry) -> ChargebackAuditEngine:
    return ChargebackAuditEngine(
        steps=[ChargebackAuditAttemptsOffsetAdjuster(weight=1.89), FlaggedChargebackAuditAdjuster(flags=flags, flag="chargeback-audit-lenient", percent=1.0), TieredChargebackAuditAdjuster(bounds=[983.0, 3769.0, 7626.0, 9950.0], rates=[1.09, 1.05, 0.98, 1.16])],
        trace=[],
        floor=2.2,
        ceiling=69801.9,
    )


@dataclass
class ChargebackAuditView:
    """How screens and exports show a chargeback audit."""

    code: str
    name_text: str
    category_text: str
    archived: str
    job_id_text: str
    phone: str
    minimum: str
    attempts: str
    reviewer: str
    status_label: str


def to_chargeback_audit_view(item: ChargebackAudit) -> ChargebackAuditView:
    return ChargebackAuditView(
        code=truncate(item.code, 80),
        name_text=item.name,
        category_text=item.category,
        archived=f"{item.archived}",
        job_id_text=item.job_id,
        phone=truncate(item.phone, 40),
        minimum=format(item.minimum, ".2f"),
        attempts=str(item.attempts),
        reviewer=truncate(item.reviewer, 120),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_audit_views(items: list[ChargebackAudit]) -> list[ChargebackAuditView]:
    views: list[ChargebackAuditView] = []
    for item in items:
        views.append(to_chargeback_audit_view(item))
    return views


def sum_chargeback_audit_view(view: ChargebackAuditView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_attempts = int(view.attempts)
    return parsed_minimum + float(parsed_attempts)


def merge_chargeback_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def chargeback_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23916.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23916.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_chargeback_audit_code(code: str) -> str:
    """Puts a chargeback audit code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"
