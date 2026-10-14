"""Certification budgets: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationBudgetStatus(StrEnum):
    """Where a certification budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CertificationBudget:
    """The record of a certification budget and its current status."""

    code: str
    label: str
    locale: str
    ends_at: int
    sequence: int
    unit: str
    grace_days: int
    category: str
    retries: int
    status: CertificationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CertificationBudgetStatus) -> bool:
        match self.status:
            case CertificationBudgetStatus.IDLE:
                match next_:
                    case CertificationBudgetStatus.DRAINING | CertificationBudgetStatus.STOPPED:
                        return True
                return False
            case CertificationBudgetStatus.WARMING:
                return next_ == CertificationBudgetStatus.READY
            case CertificationBudgetStatus.READY:
                match next_:
                    case CertificationBudgetStatus.DRAINING | CertificationBudgetStatus.STOPPED:
                        return True
                return False
            case CertificationBudgetStatus.DRAINING:
                return next_ == CertificationBudgetStatus.STOPPED
        return False

    def move_to(self, next_: CertificationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'certification budget'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.sequence) * float(self.grace_days), 2)

    def copy(self) -> CertificationBudget:
        return CertificationBudget(
            code=self.code,
            label=self.label,
            locale=self.locale,
            ends_at=self.ends_at,
            sequence=self.sequence,
            unit=self.unit,
            grace_days=self.grace_days,
            category=self.category,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_certification_budget(code: str, label: str) -> CertificationBudget:
    """Starts a certification budget in status idle."""
    return CertificationBudget(
        code=code,
        label=label,
        locale="",
        ends_at=0,
        sequence=0,
        unit="",
        grace_days=0,
        category="",
        retries=0,
        status=CertificationBudgetStatus.IDLE,
    )


class CertificationBudgetRule(Protocol):
    """A rule a certification budget must pass. Check returns its problems, or none."""

    def check(self, item: CertificationBudget) -> list[str]: ...


@dataclass
class CertificationBudgetRequiredCodeRule:
    message: str

    def check(self, item: CertificationBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationBudgetCodeLengthRule:
    max_length: int

    def check(self, item: CertificationBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationBudgetRequiredLabelRule:
    message: str

    def check(self, item: CertificationBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationBudgetValidator:
    """Runs every rule of a certification budget."""

    rules: list[CertificationBudgetRule]

    def validate(self, item: CertificationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_budget_validator() -> CertificationBudgetValidator:
    return CertificationBudgetValidator(
        rules=[CertificationBudgetRequiredCodeRule(message="certification budget needs a value"), CertificationBudgetCodeLengthRule(max_length=120), CertificationBudgetRequiredLabelRule(message="certification budget needs a value")],
    )


class CertificationBudgetStore(Protocol):
    """Keeps certification budgets by code."""

    def find(self, code: str) -> CertificationBudget | None: ...

    def save(self, item: CertificationBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationBudget]: ...


@dataclass
class MemoryCertificationBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationBudget]
    order: list[str]

    def find(self, code: str) -> CertificationBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationBudget) -> None:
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

    def list(self) -> list[CertificationBudget]:
        out: list[CertificationBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_budget_store() -> CertificationBudgetStore:
    return MemoryCertificationBudgetStore(items={}, order=[])


@dataclass
class CachedCertificationBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationBudgetStore
    entries: dict[str, CertificationBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationBudget]:
        return self.inner.list()


def new_cached_certification_budget_store(
    inner: MemoryCertificationBudgetStore,
    ttl: int,
    clock: Clock,
) -> CertificationBudgetStore:
    return CachedCertificationBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationBudgetQuery:
    """Selects certification budgets. Empty fields match all."""

    locale: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationBudget]) -> list[CertificationBudget]:
        matched: list[CertificationBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_budgets(
    store: CertificationBudgetStore,
    query: CertificationBudgetQuery,
) -> list[CertificationBudget]:
    return query.apply(store.list())


class CertificationBudgetStep(Protocol):
    """One step of the certification budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationBudget, value: float) -> float: ...


@dataclass
class PercentCertificationBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCertificationBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCertificationBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationBudgetEngine:
    """Runs the certification budget steps in order and keeps a trace of each."""

    steps: list[CertificationBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationBudget) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_budget_engine(flags: Registry) -> CertificationBudgetEngine:
    return CertificationBudgetEngine(
        steps=[PercentCertificationBudgetAdjuster(percent=-5.2), FlaggedCertificationBudgetAdjuster(flags=flags, flag="certification-budget-capped", percent=-8.9), RoundingCertificationBudgetAdjuster(step=1.0)],
        trace=[],
        floor=2.7,
        ceiling=64026.5,
    )


@dataclass
class CertificationBudgetReport:
    """Totals of certification budgets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_certification_budget_report(
    title: str,
    items: list[CertificationBudget],
    clock: Clock,
) -> CertificationBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CertificationBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationBudgetDesk:
    """Moves certification budgets through their life cycle and keeps a journal of what it did."""

    store: CertificationBudgetStore
    validator: CertificationBudgetValidator
    clock: Clock
    journal: list[str]
    engine: CertificationBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationBudgetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationBudgetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification budget {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_certification_budget_desk(
    store: CertificationBudgetStore,
    clock: Clock,
    flags: Registry,
) -> CertificationBudgetDesk:
    return CertificationBudgetDesk(
        store=store,
        validator=default_certification_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_budget_engine(flags),
    )


def classify_certification_budget(score: float) -> str:
    """Names the band a certification budget score falls in."""
    if score < 17.6:
        return "minimal"
    if score < 45.3:
        return "high"
    if score < 65.9:
        return "ok"
    return "low"


def normalize_certification_budget_code(code: str) -> str:
    """Puts a certification budget code in its canonical CB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CB-"):
        return clean
    return f"CB-{clean.replace(' ', '-')}"


def certification_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49704.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49704.0:
            break
        spent += amount
        accepted += 1
    return accepted
