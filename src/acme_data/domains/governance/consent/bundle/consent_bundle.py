"""Consent bundles: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.budget.consent_budget import ConsentBudget
from acme_data.domains.governance.consent.budget.consent_score import classify_consent_score
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ConsentBundleStatus(StrEnum):
    """Where a consent bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentBundle:
    """A consent bundle as the consent team keeps it."""

    code: str
    name: str
    schema_version: int
    row_count: int
    version: int
    status: ConsentBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentBundleStatus) -> bool:
        match self.status:
            case ConsentBundleStatus.DRAFT:
                match next_:
                    case ConsentBundleStatus.SUSPENDED:
                        return True
                return False
            case ConsentBundleStatus.PENDING:
                return next_ == ConsentBundleStatus.ACTIVE
            case ConsentBundleStatus.ACTIVE:
                return next_ == ConsentBundleStatus.SUSPENDED
            case ConsentBundleStatus.SUSPENDED:
                match next_:
                    case ConsentBundleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.row_count) - float(self.version), 2)

    def copy(self) -> ConsentBundle:
        return ConsentBundle(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            row_count=self.row_count,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consent_bundle(code: str, name: str) -> ConsentBundle:
    """Starts a consent bundle in status draft."""
    return ConsentBundle(
        code=code,
        name=name,
        schema_version=0,
        row_count=0,
        version=0,
        status=ConsentBundleStatus.DRAFT,
    )


class ConsentBundleRule(Protocol):
    """A rule a consent bundle must pass. Check returns its problems, or none."""

    def check(self, item: ConsentBundle) -> list[str]: ...


@dataclass
class ConsentBundleCodeLengthRule:
    max_length: int

    def check(self, item: ConsentBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentBundleRequiredNameRule:
    message: str

    def check(self, item: ConsentBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentBundleRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ConsentBundle) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ConsentBundleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ConsentBundle) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ConsentBundleValidator:
    """Runs every rule of a consent bundle."""

    rules: list[ConsentBundleRule]

    def validate(self, item: ConsentBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_bundle_validator() -> ConsentBundleValidator:
    return ConsentBundleValidator(
        rules=[ConsentBundleCodeLengthRule(max_length=255), ConsentBundleRequiredNameRule(message="consent bundle needs a value"), ConsentBundleRowCountRangeRule(min=32, max=255), ConsentBundleSchemaVersionRangeRule(min=32, max=86400)],
    )


class ConsentBundleStore(Protocol):
    """Keeps consent bundles by code."""

    def find(self, code: str) -> ConsentBundle | None: ...

    def save(self, item: ConsentBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentBundle]: ...


@dataclass
class MemoryConsentBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentBundle]
    order: list[str]

    def find(self, code: str) -> ConsentBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentBundle) -> None:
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

    def list(self) -> list[ConsentBundle]:
        out: list[ConsentBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_bundle_store() -> ConsentBundleStore:
    return MemoryConsentBundleStore(items={}, order=[])


@dataclass
class CachedConsentBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentBundleStore
    entries: dict[str, ConsentBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentBundle]:
        return self.inner.list()


def new_cached_consent_bundle_store(inner: MemoryConsentBundleStore, ttl: int, clock: Clock) -> ConsentBundleStore:
    return CachedConsentBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentBundleQuery:
    """Selects consent bundles. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentBundle]) -> list[ConsentBundle]:
        matched: list[ConsentBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_bundles(store: ConsentBundleStore, query: ConsentBundleQuery) -> list[ConsentBundle]:
    return query.apply(store.list())


class ConsentBundleStep(Protocol):
    """One step of the consent bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentBundle, value: float) -> float: ...


@dataclass
class PercentConsentBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsentBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredConsentBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapConsentBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsentBundleVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ConsentBundle, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumConsentBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConsentBundleEngine:
    """Runs the consent bundle steps in order and keeps a trace of each."""

    steps: list[ConsentBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsentBundle) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ConsentBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consent_bundle_engine() -> ConsentBundleEngine:
    return ConsentBundleEngine(
        steps=[PercentConsentBundleAdjuster(percent=-0.4), RoundingConsentBundleAdjuster(step=0.25), TieredConsentBundleAdjuster(bounds=[3996.0, 5964.0], rates=[1.03, 1.08]), CapConsentBundleAdjuster(cap=22565.0), ConsentBundleVersionOffsetAdjuster(weight=0.66), MinimumConsentBundleAdjuster(minimum=14.1)],
        trace=[],
        floor=2.6,
        ceiling=52007.1,
    )


@dataclass
class ConsentBundleWorkflow:
    """Moves consent bundles through their life cycle and keeps a journal of what it did."""

    store: ConsentBundleStore
    validator: ConsentBundleValidator
    clock: Clock
    journal: list[str]
    engine: ConsentBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentBundleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentBundleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent bundle {code} not found")
        result = self.engine.price(item)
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


def new_consent_bundle_workflow(store: ConsentBundleStore, clock: Clock) -> ConsentBundleWorkflow:
    return ConsentBundleWorkflow(
        store=store,
        validator=default_consent_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_bundle_engine(),
    )


def normalize_consent_bundle_code(code: str) -> str:
    """Puts a consent bundle code in its canonical CB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CB-"):
        return clean
    return f"CB-{clean.replace(' ', '-')}"


def consent_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def consent_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34925.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34925.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_consent_budgets_for_bundle(items: list[ConsentBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_consent_bundles_from_budget(items: list[ConsentBudget]) -> list[ConsentBundle]:
    out: list[ConsentBundle] = []
    for item in items:
        derived = new_consent_bundle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_consent_bundle(item: ConsentBundle) -> str:
    return classify_consent_score(item.weighted_load())
