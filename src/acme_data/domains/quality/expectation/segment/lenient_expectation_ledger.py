"""Lenient expectation ledgers: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.manifests.capped_quarantine_manifest import (
    classify_capped_quarantine_manifest,
)
from acme_data.domains.quality.quarantine.manifests.quarantine_review import QuarantineReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientExpectationLedgerStatus(StrEnum):
    """Where a lenient expectation ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientExpectationLedger:
    """A lenient expectation ledger as the expectation team keeps it."""

    code: str
    title: str
    discount: float
    label: str
    description: str
    name: str
    model_id: str
    approved: bool
    capacity: int
    column: str
    score: float
    status: LenientExpectationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationLedgerStatus) -> bool:
        match self.status:
            case LenientExpectationLedgerStatus.REQUESTED:
                match next_:
                    case LenientExpectationLedgerStatus.REVOKED | LenientExpectationLedgerStatus.EXPIRED:
                        return True
                return False
            case LenientExpectationLedgerStatus.GRANTED:
                return next_ == LenientExpectationLedgerStatus.EXPIRED
            case LenientExpectationLedgerStatus.REVOKED:
                match next_:
                    case LenientExpectationLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExpectationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.capacity) + self.score, 2)

    def copy(self) -> LenientExpectationLedger:
        return LenientExpectationLedger(
            code=self.code,
            title=self.title,
            discount=self.discount,
            label=self.label,
            description=self.description,
            name=self.name,
            model_id=self.model_id,
            approved=self.approved,
            capacity=self.capacity,
            column=self.column,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_expectation_ledger(code: str, title: str) -> LenientExpectationLedger:
    """Starts a lenient expectation ledger in status requested."""
    return LenientExpectationLedger(
        code=code,
        title=title,
        discount=0.0,
        label="",
        description="",
        name="",
        model_id="",
        approved=False,
        capacity=0,
        column="",
        score=0.0,
        status=LenientExpectationLedgerStatus.REQUESTED,
    )


class LenientExpectationLedgerRule(Protocol):
    """A rule a lenient expectation ledger must pass. Check returns its problems, or none."""

    def check(self, item: LenientExpectationLedger) -> list[str]: ...


@dataclass
class LenientExpectationLedgerCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LenientExpectationLedger) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LenientExpectationLedgerRequiredCodeRule:
    message: str

    def check(self, item: LenientExpectationLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientExpectationLedgerLabelLengthRule:
    max_length: int

    def check(self, item: LenientExpectationLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExpectationLedgerTitleLengthRule:
    max_length: int

    def check(self, item: LenientExpectationLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExpectationLedgerApprovedGuardRule:
    limit: float

    def check(self, item: LenientExpectationLedger) -> list[str]:
        if item.approved and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while approved"]
        return []


@dataclass
class LenientExpectationLedgerValidator:
    """Runs every rule of a lenient expectation ledger."""

    rules: list[LenientExpectationLedgerRule]

    def validate(self, item: LenientExpectationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientExpectationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExpectationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_expectation_ledger_validator() -> LenientExpectationLedgerValidator:
    return LenientExpectationLedgerValidator(
        rules=[LenientExpectationLedgerCapacityRangeRule(min=80, max=120), LenientExpectationLedgerRequiredCodeRule(message="lenient expectation ledger needs an entry"), LenientExpectationLedgerLabelLengthRule(max_length=64), LenientExpectationLedgerTitleLengthRule(max_length=86400), LenientExpectationLedgerApprovedGuardRule(limit=5.0)],
    )


class LenientExpectationLedgerStore(Protocol):
    """Keeps lenient expectation ledgers by code."""

    def find(self, code: str) -> LenientExpectationLedger | None: ...

    def save(self, item: LenientExpectationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExpectationLedger]: ...


@dataclass
class MemoryLenientExpectationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExpectationLedger]
    order: list[str]

    def find(self, code: str) -> LenientExpectationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExpectationLedger) -> None:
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

    def list(self) -> list[LenientExpectationLedger]:
        out: list[LenientExpectationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_expectation_ledger_store() -> LenientExpectationLedgerStore:
    return MemoryLenientExpectationLedgerStore(items={}, order=[])


@dataclass
class CachedLenientExpectationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExpectationLedgerStore
    entries: dict[str, LenientExpectationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExpectationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExpectationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExpectationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExpectationLedger]:
        return self.inner.list()


def new_cached_lenient_expectation_ledger_store(
    inner: MemoryLenientExpectationLedgerStore,
    ttl: int,
    clock: Clock,
) -> LenientExpectationLedgerStore:
    return CachedLenientExpectationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExpectationLedgerQuery:
    """Selects lenient expectation ledgers. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExpectationLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExpectationLedger]) -> list[LenientExpectationLedger]:
        matched: list[LenientExpectationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_expectation_ledgers(
    store: LenientExpectationLedgerStore,
    query: LenientExpectationLedgerQuery,
) -> list[LenientExpectationLedger]:
    return query.apply(store.list())


class LenientExpectationLedgerModifier(Protocol):
    """One step of the lenient expectation ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExpectationLedger, value: float) -> float: ...


@dataclass
class RoundingLenientExpectationLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientExpectationLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientExpectationLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientExpectationLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientExpectationLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientExpectationLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientExpectationLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExpectationLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientExpectationLedgerEngine:
    """Runs the lenient expectation ledger steps in order and keeps a trace of each."""

    steps: list[LenientExpectationLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientExpectationLedger) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[LenientExpectationLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_expectation_ledger_engine() -> LenientExpectationLedgerEngine:
    return LenientExpectationLedgerEngine(
        steps=[RoundingLenientExpectationLedgerAdjuster(step=5.0), CapLenientExpectationLedgerAdjuster(cap=3771.0), MinimumLenientExpectationLedgerAdjuster(minimum=17.0), TieredLenientExpectationLedgerAdjuster(bounds=[3793.0, 8042.0, 8267.0, 8466.0], rates=[1.1, 1.15, 1.17, 0.93])],
        trace=[],
        floor=2.0,
        ceiling=12972.7,
    )


@dataclass
class LenientExpectationLedgerReport:
    """Totals of lenient expectation ledgers by title."""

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


def build_lenient_expectation_ledger_report(
    title: str,
    items: list[LenientExpectationLedger],
    clock: Clock,
) -> LenientExpectationLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientExpectationLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientExpectationLedgerDesk:
    """Moves lenient expectation ledgers through their life cycle and keeps a journal of what it did."""

    store: LenientExpectationLedgerStore
    validator: LenientExpectationLedgerValidator
    clock: Clock
    journal: list[str]
    engine: LenientExpectationLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient expectation ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientExpectationLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient expectation ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientExpectationLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient expectation ledger {code} not found")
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


def new_lenient_expectation_ledger_desk(
    store: LenientExpectationLedgerStore,
    clock: Clock,
) -> LenientExpectationLedgerDesk:
    return LenientExpectationLedgerDesk(
        store=store,
        validator=default_lenient_expectation_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_expectation_ledger_engine(),
    )


def classify_lenient_expectation_ledger(score: float) -> str:
    """Names the band a lenient expectation ledger score falls in."""
    if score < 24.0:
        return "ok"
    if score < 36.7:
        return "critical"
    if score < 67.8:
        return "low"
    if score < 73.2:
        return "high"
    return "elevated"


def normalize_lenient_expectation_ledger_code(code: str) -> str:
    """Puts a lenient expectation ledger code in its canonical LEL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LEL-"):
        return clean
    return f"LEL-{clean.replace(' ', '-')}"


def summarize_quarantine_reviews_for_ledger(items: list[QuarantineReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_lenient_expectation_ledgers_from_review(items: list[QuarantineReview]) -> list[LenientExpectationLedger]:
    out: list[LenientExpectationLedger] = []
    for item in items:
        derived = new_lenient_expectation_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_lenient_expectation_ledger(item: LenientExpectationLedger) -> str:
    return classify_capped_quarantine_manifest(item.effective_exposure())
