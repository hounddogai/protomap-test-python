"""Capped notebook agreements: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedNotebookAgreementStatus(StrEnum):
    """Where a capped notebook agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedNotebookAgreement:
    """A capped notebook agreement as the notebook team keeps it."""

    code: str
    name: str
    sequence: int
    margin: float
    created_at: int
    version: int
    column: str
    country: str
    attempts: int
    status: CappedNotebookAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedNotebookAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedNotebookAgreementStatus) -> bool:
        match self.status:
            case CappedNotebookAgreementStatus.DRAFT:
                return next_ == CappedNotebookAgreementStatus.ACTIVE
            case CappedNotebookAgreementStatus.PENDING:
                match next_:
                    case CappedNotebookAgreementStatus.CLOSED:
                        return True
                return False
            case CappedNotebookAgreementStatus.ACTIVE:
                return next_ == CappedNotebookAgreementStatus.CLOSED
            case CappedNotebookAgreementStatus.SUSPENDED:
                return next_ == CappedNotebookAgreementStatus.CLOSED
        return False

    def move_to(self, next_: CappedNotebookAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped notebook agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'capped notebook agreement'} {self.code}"

    def effective_total(self) -> float:
        return round(self.margin - float(self.version), 2)

    def copy(self) -> CappedNotebookAgreement:
        return CappedNotebookAgreement(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            margin=self.margin,
            created_at=self.created_at,
            version=self.version,
            column=self.column,
            country=self.country,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_notebook_agreement(code: str, name: str) -> CappedNotebookAgreement:
    """Starts a capped notebook agreement in status draft."""
    return CappedNotebookAgreement(
        code=code,
        name=name,
        sequence=0,
        margin=0.0,
        created_at=0,
        version=0,
        column="",
        country="",
        attempts=0,
        status=CappedNotebookAgreementStatus.DRAFT,
    )


class CappedNotebookAgreementRule(Protocol):
    """A rule a capped notebook agreement must pass. Check returns its problems, or none."""

    def check(self, item: CappedNotebookAgreement) -> list[str]: ...


@dataclass
class CappedNotebookAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedNotebookAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class CappedNotebookAgreementCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedNotebookAgreement) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class CappedNotebookAgreementRequiredCodeRule:
    message: str

    def check(self, item: CappedNotebookAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedNotebookAgreementCountryLengthRule:
    max_length: int

    def check(self, item: CappedNotebookAgreement) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedNotebookAgreementRequiredNameRule:
    message: str

    def check(self, item: CappedNotebookAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedNotebookAgreementNameLengthRule:
    max_length: int

    def check(self, item: CappedNotebookAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedNotebookAgreementValidator:
    """Runs every rule of a capped notebook agreement."""

    rules: list[CappedNotebookAgreementRule]

    def validate(self, item: CappedNotebookAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedNotebookAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedNotebookAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_notebook_agreement_validator() -> CappedNotebookAgreementValidator:
    return CappedNotebookAgreementValidator(
        rules=[CappedNotebookAgreementAllowedCodeRule(allowed=[]), CappedNotebookAgreementCreatedAtRangeRule(min=120, max=255), CappedNotebookAgreementRequiredCodeRule(message="capped notebook agreement needs an entry"), CappedNotebookAgreementCountryLengthRule(max_length=16), CappedNotebookAgreementRequiredNameRule(message="capped notebook agreement needs an entry"), CappedNotebookAgreementNameLengthRule(max_length=64)],
    )


class CappedNotebookAgreementStore(Protocol):
    """Keeps capped notebook agreements by code."""

    def find(self, code: str) -> CappedNotebookAgreement | None: ...

    def save(self, item: CappedNotebookAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedNotebookAgreement]: ...


@dataclass
class MemoryCappedNotebookAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedNotebookAgreement]
    order: list[str]

    def find(self, code: str) -> CappedNotebookAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedNotebookAgreement) -> None:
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

    def list(self) -> list[CappedNotebookAgreement]:
        out: list[CappedNotebookAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_notebook_agreement_store() -> CappedNotebookAgreementStore:
    return MemoryCappedNotebookAgreementStore(items={}, order=[])


@dataclass
class CachedCappedNotebookAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedNotebookAgreementStore
    entries: dict[str, CappedNotebookAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedNotebookAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedNotebookAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedNotebookAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedNotebookAgreement]:
        return self.inner.list()


def new_cached_capped_notebook_agreement_store(
    inner: MemoryCappedNotebookAgreementStore,
    ttl: int,
    clock: Clock,
) -> CappedNotebookAgreementStore:
    return CachedCappedNotebookAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedNotebookAgreementQuery:
    """Selects capped notebook agreements. Empty fields match all."""

    country: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedNotebookAgreement) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedNotebookAgreement]) -> list[CappedNotebookAgreement]:
        matched: list[CappedNotebookAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_notebook_agreements(
    store: CappedNotebookAgreementStore,
    query: CappedNotebookAgreementQuery,
) -> list[CappedNotebookAgreement]:
    return query.apply(store.list())


class CappedNotebookAgreementFactor(Protocol):
    """One step of the capped notebook agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedNotebookAgreement, value: float) -> float: ...


@dataclass
class CapCappedNotebookAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedNotebookAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedNotebookAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedNotebookAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedNotebookAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedNotebookAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryCappedNotebookAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CappedNotebookAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedNotebookAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedNotebookAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedNotebookAgreementEngine:
    """Runs the capped notebook agreement steps in order and keeps a trace of each."""

    steps: list[CappedNotebookAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedNotebookAgreement) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[CappedNotebookAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_notebook_agreement_engine() -> CappedNotebookAgreementEngine:
    return CappedNotebookAgreementEngine(
        steps=[CapCappedNotebookAgreementAdjuster(cap=16063.0), RoundingCappedNotebookAgreementAdjuster(step=0.1), TieredCappedNotebookAgreementAdjuster(bounds=[349.0, 1246.0, 4470.0, 4848.0], rates=[1.0, 1.08, 0.98, 1.13]), CountryCappedNotebookAgreementAdjuster(factors={"central": 1.3, "west": 1.02, "north": 0.76}), PercentCappedNotebookAgreementAdjuster(percent=6.0)],
        trace=[],
        floor=3.6,
        ceiling=94646.8,
    )


@dataclass
class CappedNotebookAgreementReport:
    """Totals of capped notebook agreements by country."""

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


def build_capped_notebook_agreement_report(
    title: str,
    items: list[CappedNotebookAgreement],
    clock: Clock,
) -> CappedNotebookAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedNotebookAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedNotebookAgreementManager:
    """Moves capped notebook agreements through their life cycle and keeps a journal of what it did."""

    store: CappedNotebookAgreementStore
    validator: CappedNotebookAgreementValidator
    clock: Clock
    journal: list[str]
    engine: CappedNotebookAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedNotebookAgreementStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedNotebookAgreementStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook agreement {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_notebook_agreement_manager(
    store: CappedNotebookAgreementStore,
    clock: Clock,
) -> CappedNotebookAgreementManager:
    return CappedNotebookAgreementManager(
        store=store,
        validator=default_capped_notebook_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_notebook_agreement_engine(),
    )


def merge_capped_notebook_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_notebook_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_capped_notebook_agreement_code(code: str) -> str:
    """Puts a capped notebook agreement code in its canonical CNA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CNA-"):
        return clean
    return f"CNA-{clean.replace(' ', '-')}"


def probe_capped_notebook_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-notebook-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
