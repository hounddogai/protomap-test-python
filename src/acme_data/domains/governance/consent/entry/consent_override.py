"""Consent overrides: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentOverrideStatus(StrEnum):
    """Where a consent override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentOverride:
    """The record of a consent override and its current status."""

    code: str
    title: str
    category: str
    checksum: str
    discount: float
    status: ConsentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentOverrideStatus) -> bool:
        match self.status:
            case ConsentOverrideStatus.DRAFT:
                match next_:
                    case ConsentOverrideStatus.ACTIVE | ConsentOverrideStatus.SUSPENDED:
                        return True
                return False
            case ConsentOverrideStatus.PENDING:
                match next_:
                    case ConsentOverrideStatus.SUSPENDED | ConsentOverrideStatus.CLOSED:
                        return True
                return False
            case ConsentOverrideStatus.ACTIVE:
                return next_ == ConsentOverrideStatus.CLOSED
            case ConsentOverrideStatus.SUSPENDED:
                return next_ == ConsentOverrideStatus.CLOSED
        return False

    def move_to(self, next_: ConsentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consent override'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> ConsentOverride:
        return ConsentOverride(
            code=self.code,
            title=self.title,
            category=self.category,
            checksum=self.checksum,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consent_override(code: str, title: str) -> ConsentOverride:
    """Starts a consent override in status draft."""
    return ConsentOverride(
        code=code,
        title=title,
        category="",
        checksum="",
        discount=0.0,
        status=ConsentOverrideStatus.DRAFT,
    )


class ConsentOverrideRule(Protocol):
    """A rule a consent override must pass. Check returns its problems, or none."""

    def check(self, item: ConsentOverride) -> list[str]: ...


@dataclass
class ConsentOverrideAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: ConsentOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is not allowed"]
        return []


@dataclass
class ConsentOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ConsentOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentOverrideDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ConsentOverride) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ConsentOverrideChecksumLengthRule:
    max_length: int

    def check(self, item: ConsentOverride) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentOverrideCodePrefixRule:
    prefix: str

    def check(self, item: ConsentOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentOverrideRequiredTitleRule:
    message: str

    def check(self, item: ConsentOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentOverrideValidator:
    """Runs every rule of a consent override."""

    rules: list[ConsentOverrideRule]

    def validate(self, item: ConsentOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_override_validator() -> ConsentOverrideValidator:
    return ConsentOverrideValidator(
        rules=[ConsentOverrideAllowedCategoryRule(allowed=["capped"]), ConsentOverrideCodeLengthRule(max_length=16), ConsentOverrideDiscountRangeRule(min=0.6, max=2916.0), ConsentOverrideChecksumLengthRule(max_length=1000), ConsentOverrideCodePrefixRule(prefix="Q"), ConsentOverrideRequiredTitleRule(message="consent override needs this field")],
    )


class ConsentOverrideStore(Protocol):
    """Keeps consent overrides by code."""

    def find(self, code: str) -> ConsentOverride | None: ...

    def save(self, item: ConsentOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentOverride]: ...


@dataclass
class MemoryConsentOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentOverride]
    order: list[str]

    def find(self, code: str) -> ConsentOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentOverride) -> None:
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

    def list(self) -> list[ConsentOverride]:
        out: list[ConsentOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_override_store() -> ConsentOverrideStore:
    return MemoryConsentOverrideStore(items={}, order=[])


@dataclass
class CachedConsentOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentOverrideStore
    entries: dict[str, ConsentOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentOverride]:
        return self.inner.list()


def new_cached_consent_override_store(
    inner: MemoryConsentOverrideStore,
    ttl: int,
    clock: Clock,
) -> ConsentOverrideStore:
    return CachedConsentOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentOverrideQuery:
    """Selects consent overrides. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentOverride]) -> list[ConsentOverride]:
        matched: list[ConsentOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_overrides(store: ConsentOverrideStore, query: ConsentOverrideQuery) -> list[ConsentOverride]:
    return query.apply(store.list())


class ConsentOverrideModifier(Protocol):
    """One step of the consent override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentOverride, value: float) -> float: ...


@dataclass
class FlaggedConsentOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentOverrideDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: ConsentOverride, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class PercentConsentOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsentOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryConsentOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ConsentOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConsentOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsentOverrideEngine:
    """Runs the consent override steps in order and keeps a trace of each."""

    steps: list[ConsentOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentOverride) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_override_engine(flags: Registry) -> ConsentOverrideEngine:
    return ConsentOverrideEngine(
        steps=[FlaggedConsentOverrideAdjuster(flags=flags, flag="consent-override-scheduled", percent=-9.0), ConsentOverrideDiscountOffsetAdjuster(weight=0.76), PercentConsentOverrideAdjuster(percent=-17.0), MinimumConsentOverrideAdjuster(minimum=39.3), CategoryConsentOverrideAdjuster(factors={"west": 1.09, "east": 0.93, "north": 1.1}), TieredConsentOverrideAdjuster(bounds=[4943.0, 9116.0], rates=[0.97, 1.05])],
        trace=[],
        floor=3.7,
        ceiling=17587.3,
    )


@dataclass
class ConsentOverrideReport:
    """Totals of consent overrides by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_consent_override_report(title: str, items: list[ConsentOverride], clock: Clock) -> ConsentOverrideReport:
    groups: dict[str, list[ConsentOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ConsentOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentOverrideManager:
    """Moves consent overrides through their life cycle and keeps a journal of what it did."""

    store: ConsentOverrideStore
    validator: ConsentOverrideValidator
    clock: Clock
    journal: list[str]
    engine: ConsentOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent override {code} not found")
        result = self.engine.run(item)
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


def new_consent_override_manager(
    store: ConsentOverrideStore,
    clock: Clock,
    flags: Registry,
) -> ConsentOverrideManager:
    return ConsentOverrideManager(
        store=store,
        validator=default_consent_override_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_override_engine(flags),
    )


def merge_consent_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_consent_override_code(code: str) -> str:
    """Puts a consent override code in its canonical CO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CO-"):
        return clean
    return f"CO-{clean.replace(' ', '-')}"


def consent_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
