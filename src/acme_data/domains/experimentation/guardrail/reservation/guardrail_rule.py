"""Guardrail rules: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.snapshot.variant_snapshot import (
    VariantSnapshot,
    variant_snapshot_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailRuleStatus(StrEnum):
    """Where a guardrail rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GuardrailRule:
    """A guardrail rule. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    phone: str
    title: str
    schema_version: int
    cost: float
    status: GuardrailRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GuardrailRuleStatus) -> bool:
        match self.status:
            case GuardrailRuleStatus.NEW:
                match next_:
                    case GuardrailRuleStatus.RUNNING | GuardrailRuleStatus.FAILED:
                        return True
                return False
            case GuardrailRuleStatus.QUEUED:
                return next_ == GuardrailRuleStatus.RUNNING or next_ == GuardrailRuleStatus.FAILED
            case GuardrailRuleStatus.RUNNING:
                match next_:
                    case GuardrailRuleStatus.DONE | GuardrailRuleStatus.FAILED:
                        return True
                return False
            case GuardrailRuleStatus.DONE:
                return next_ == GuardrailRuleStatus.FAILED
        return False

    def move_to(self, next_: GuardrailRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(self.cost * self.ratio, 2)

    def copy(self) -> GuardrailRule:
        return GuardrailRule(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            phone=self.phone,
            title=self.title,
            schema_version=self.schema_version,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_guardrail_rule(code: str, label: str) -> GuardrailRule:
    """Starts a guardrail rule in status new."""
    return GuardrailRule(
        code=code,
        label=label,
        ratio=0.0,
        phone="",
        title="",
        schema_version=0,
        cost=0.0,
        status=GuardrailRuleStatus.NEW,
    )


class GuardrailRuleRule(Protocol):
    """A rule a guardrail rule must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailRule) -> list[str]: ...


@dataclass
class GuardrailRuleCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailRuleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailRule) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class GuardrailRuleCostRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailRule) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailRuleValidator:
    """Runs every rule of a guardrail rule."""

    rules: list[GuardrailRuleRule]

    def validate(self, item: GuardrailRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_rule_validator() -> GuardrailRuleValidator:
    return GuardrailRuleValidator(
        rules=[GuardrailRuleCodeLengthRule(max_length=1000), GuardrailRuleSchemaVersionRangeRule(min=120, max=86400), GuardrailRuleCostRangeRule(min=9.6, max=980.5)],
    )


class GuardrailRuleStore(Protocol):
    """Keeps guardrail rules by code."""

    def find(self, code: str) -> GuardrailRule | None: ...

    def save(self, item: GuardrailRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailRule]: ...


@dataclass
class MemoryGuardrailRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailRule]
    order: list[str]

    def find(self, code: str) -> GuardrailRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailRule) -> None:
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

    def list(self) -> list[GuardrailRule]:
        out: list[GuardrailRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_rule_store() -> GuardrailRuleStore:
    return MemoryGuardrailRuleStore(items={}, order=[])


@dataclass
class CachedGuardrailRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailRuleStore
    entries: dict[str, GuardrailRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailRule]:
        return self.inner.list()


def new_cached_guardrail_rule_store(inner: MemoryGuardrailRuleStore, ttl: int, clock: Clock) -> GuardrailRuleStore:
    return CachedGuardrailRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailRuleQuery:
    """Selects guardrail rules. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailRule]) -> list[GuardrailRule]:
        matched: list[GuardrailRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_rules(store: GuardrailRuleStore, query: GuardrailRuleQuery) -> list[GuardrailRule]:
    return query.apply(store.list())


class GuardrailRuleStep(Protocol):
    """One step of the guardrail rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailRule, value: float) -> float: ...


@dataclass
class PercentGuardrailRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGuardrailRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GuardrailRuleEngine:
    """Runs the guardrail rule steps in order and keeps a trace of each."""

    steps: list[GuardrailRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GuardrailRule) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_guardrail_rule_engine() -> GuardrailRuleEngine:
    return GuardrailRuleEngine(
        steps=[PercentGuardrailRuleAdjuster(percent=16.9), TieredGuardrailRuleAdjuster(bounds=[657.0, 2830.0, 4795.0, 6304.0], rates=[0.82, 1.18, 1.09, 1.08]), CapGuardrailRuleAdjuster(cap=25941.0)],
        trace=[],
        floor=2.5,
        ceiling=12927.0,
    )


@dataclass
class GuardrailRuleReport:
    """Totals of guardrail rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_guardrail_rule_report(title: str, items: list[GuardrailRule], clock: Clock) -> GuardrailRuleReport:
    groups: dict[str, list[GuardrailRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return GuardrailRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailRuleCoordinator:
    """Moves guardrail rules through their life cycle and keeps a journal of what it did."""

    store: GuardrailRuleStore
    validator: GuardrailRuleValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailRuleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailRuleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail rule {code} not found")
        result = self.engine.price(item)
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


def new_guardrail_rule_coordinator(store: GuardrailRuleStore, clock: Clock) -> GuardrailRuleCoordinator:
    return GuardrailRuleCoordinator(
        store=store,
        validator=default_guardrail_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_rule_engine(),
    )


def merge_guardrail_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_guardrail_rule(score: float) -> str:
    """Names the band a guardrail rule score falls in."""
    if score < 2.4:
        return "medium"
    if score < 15.5:
        return "minimal"
    return "critical"


def normalize_guardrail_rule_code(code: str) -> str:
    """Puts a guardrail rule code in its canonical GR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GR-"):
        return clean
    return f"GR-{clean.replace(' ', '-')}"


def summarize_variant_snapshots_for_rule(items: list[VariantSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_guardrail_rules_from_snapshot(items: list[VariantSnapshot]) -> list[GuardrailRule]:
    out: list[GuardrailRule] = []
    for item in items:
        derived = new_guardrail_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_guardrail_rule(item: GuardrailRule) -> str:
    return variant_snapshot_bucket(item.net_total())
