"""Expectation audits: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.agreement.scheduled_incident_baseline import ScheduledIncidentBaseline
from acme_data.domains.quality.incident.agreement.tiered_incident_policy import classify_tiered_incident_policy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationAuditStatus(StrEnum):
    """Where a expectation audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExpectationAudit:
    """A expectation audit as the expectation team keeps it."""

    code: str
    name: str
    title: str
    expires_at: int
    rate: float
    window_days: int
    status: ExpectationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationAuditStatus) -> bool:
        match self.status:
            case ExpectationAuditStatus.CREATED:
                match next_:
                    case ExpectationAuditStatus.PUBLISHED:
                        return True
                return False
            case ExpectationAuditStatus.VALIDATED:
                match next_:
                    case ExpectationAuditStatus.RETIRED:
                        return True
                return False
            case ExpectationAuditStatus.PUBLISHED:
                return next_ == ExpectationAuditStatus.RETIRED
        return False

    def move_to(self, next_: ExpectationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.window_days) + self.rate, 2)

    def copy(self) -> ExpectationAudit:
        return ExpectationAudit(
            code=self.code,
            name=self.name,
            title=self.title,
            expires_at=self.expires_at,
            rate=self.rate,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_expectation_audit(code: str, name: str) -> ExpectationAudit:
    """Starts a expectation audit in status created."""
    return ExpectationAudit(
        code=code,
        name=name,
        title="",
        expires_at=0,
        rate=0.0,
        window_days=0,
        status=ExpectationAuditStatus.CREATED,
    )


class ExpectationAuditRule(Protocol):
    """A rule a expectation audit must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationAudit) -> list[str]: ...


@dataclass
class ExpectationAuditTitleLengthRule:
    max_length: int

    def check(self, item: ExpectationAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationAuditRequiredCodeRule:
    message: str

    def check(self, item: ExpectationAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationAuditNameLengthRule:
    max_length: int

    def check(self, item: ExpectationAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationAuditAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExpectationAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class ExpectationAuditCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationAuditExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationAudit) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ExpectationAuditValidator:
    """Runs every rule of a expectation audit."""

    rules: list[ExpectationAuditRule]

    def validate(self, item: ExpectationAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_audit_validator() -> ExpectationAuditValidator:
    return ExpectationAuditValidator(
        rules=[ExpectationAuditTitleLengthRule(max_length=1000), ExpectationAuditRequiredCodeRule(message="expectation audit needs an entry"), ExpectationAuditNameLengthRule(max_length=3600), ExpectationAuditAllowedNameRule(allowed=["legacy", "legacy", "tiered"]), ExpectationAuditCodePrefixRule(prefix="ACM"), ExpectationAuditExpiresAtRangeRule(min=120, max=255)],
    )


class ExpectationAuditStore(Protocol):
    """Keeps expectation audits by code."""

    def find(self, code: str) -> ExpectationAudit | None: ...

    def save(self, item: ExpectationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationAudit]: ...


@dataclass
class MemoryExpectationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationAudit]
    order: list[str]

    def find(self, code: str) -> ExpectationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationAudit) -> None:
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

    def list(self) -> list[ExpectationAudit]:
        out: list[ExpectationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_audit_store() -> ExpectationAuditStore:
    return MemoryExpectationAuditStore(items={}, order=[])


@dataclass
class CachedExpectationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationAuditStore
    entries: dict[str, ExpectationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationAudit]:
        return self.inner.list()


def new_cached_expectation_audit_store(
    inner: MemoryExpectationAuditStore,
    ttl: int,
    clock: Clock,
) -> ExpectationAuditStore:
    return CachedExpectationAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationAuditQuery:
    """Selects expectation audits. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationAudit]) -> list[ExpectationAudit]:
        matched: list[ExpectationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_audits(store: ExpectationAuditStore, query: ExpectationAuditQuery) -> list[ExpectationAudit]:
    return query.apply(store.list())


class ExpectationAuditModifier(Protocol):
    """One step of the expectation audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationAudit, value: float) -> float: ...


@dataclass
class NameExpectationAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ExpectationAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExpectationAuditRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ExpectationAudit, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class CapExpectationAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExpectationAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationAuditEngine:
    """Runs the expectation audit steps in order and keeps a trace of each."""

    steps: list[ExpectationAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationAudit) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ExpectationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_audit_engine() -> ExpectationAuditEngine:
    return ExpectationAuditEngine(
        steps=[NameExpectationAuditAdjuster(factors={"retail": 1.02, "online": 1.34, "south": 1.16}), ExpectationAuditRateOffsetAdjuster(weight=1.77), CapExpectationAuditAdjuster(cap=25251.0), PercentExpectationAuditAdjuster(percent=13.5)],
        trace=[],
        floor=3.8,
        ceiling=67156.3,
    )


@dataclass
class ExpectationAuditReport:
    """Totals of expectation audits by name."""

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


def build_expectation_audit_report(
    title: str,
    items: list[ExpectationAudit],
    clock: Clock,
) -> ExpectationAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExpectationAuditCoordinator:
    """Moves expectation audits through their life cycle and keeps a journal of what it did."""

    store: ExpectationAuditStore
    validator: ExpectationAuditValidator
    clock: Clock
    journal: list[str]
    engine: ExpectationAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation audit {code} not found")
        result = self.engine.evaluate(item)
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


def new_expectation_audit_coordinator(store: ExpectationAuditStore, clock: Clock) -> ExpectationAuditCoordinator:
    return ExpectationAuditCoordinator(
        store=store,
        validator=default_expectation_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_expectation_audit_engine(),
    )


def normalize_expectation_audit_code(code: str) -> str:
    """Puts a expectation audit code in its canonical EA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EA-"):
        return clean
    return f"EA-{clean.replace(' ', '-')}"


def expectation_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def expectation_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72361.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72361.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_expectation_audit(score: float) -> str:
    """Names the band a expectation audit score falls in."""
    if score < 41.7:
        return "high"
    if score < 84.9:
        return "minimal"
    if score < 95.9:
        return "elevated"
    return "low"


def summarize_scheduled_incident_baselines_for_audit(items: list[ScheduledIncidentBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_expectation_audits_from_baseline(items: list[ScheduledIncidentBaseline]) -> list[ExpectationAudit]:
    out: list[ExpectationAudit] = []
    for item in items:
        derived = new_expectation_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_expectation_audit(item: ExpectationAudit) -> str:
    return classify_tiered_incident_policy(item.weighted_total())
