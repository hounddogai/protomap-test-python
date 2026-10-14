"""Schema rules: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaRuleStatus(StrEnum):
    """Where a schema rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SchemaRule:
    """A schema rule as the schema team keeps it."""

    code: str
    title: str
    category: str
    score: float
    starts_at: int
    column: str
    ends_at: int
    maximum: float
    capacity: int
    source: str
    status: SchemaRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SchemaRuleStatus) -> bool:
        match self.status:
            case SchemaRuleStatus.OPEN:
                return next_ == SchemaRuleStatus.RESOLVED or next_ == SchemaRuleStatus.ARCHIVED
            case SchemaRuleStatus.IN_REVIEW:
                return next_ == SchemaRuleStatus.RESOLVED
            case SchemaRuleStatus.RESOLVED:
                match next_:
                    case SchemaRuleStatus.REOPENED | SchemaRuleStatus.ARCHIVED:
                        return True
                return False
            case SchemaRuleStatus.REOPENED:
                return next_ == SchemaRuleStatus.ARCHIVED
        return False

    def move_to(self, next_: SchemaRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(self.maximum * float(self.starts_at), 2)

    def copy(self) -> SchemaRule:
        return SchemaRule(
            code=self.code,
            title=self.title,
            category=self.category,
            score=self.score,
            starts_at=self.starts_at,
            column=self.column,
            ends_at=self.ends_at,
            maximum=self.maximum,
            capacity=self.capacity,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_schema_rule(code: str, title: str) -> SchemaRule:
    """Starts a schema rule in status open."""
    return SchemaRule(
        code=code,
        title=title,
        category="",
        score=0.0,
        starts_at=0,
        column="",
        ends_at=0,
        maximum=0.0,
        capacity=0,
        source="",
        status=SchemaRuleStatus.OPEN,
    )


class SchemaRuleRule(Protocol):
    """A rule a schema rule must pass. Check returns its problems, or none."""

    def check(self, item: SchemaRule) -> list[str]: ...


@dataclass
class SchemaRuleCodePrefixRule:
    prefix: str

    def check(self, item: SchemaRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaRuleWindowRule:
    max_span: int

    def check(self, item: SchemaRule) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class SchemaRuleRequiredColumnRule:
    message: str

    def check(self, item: SchemaRule) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaRuleRequiredTitleRule:
    message: str

    def check(self, item: SchemaRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaRuleValidator:
    """Runs every rule of a schema rule."""

    rules: list[SchemaRuleRule]

    def validate(self, item: SchemaRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_rule_validator() -> SchemaRuleValidator:
    return SchemaRuleValidator(
        rules=[SchemaRuleCodePrefixRule(prefix="X"), SchemaRuleWindowRule(max_span=32), SchemaRuleRequiredColumnRule(message="schema rule needs a value"), SchemaRuleRequiredTitleRule(message="schema rule needs this field")],
    )


class SchemaRuleStore(Protocol):
    """Keeps schema rules by code."""

    def find(self, code: str) -> SchemaRule | None: ...

    def save(self, item: SchemaRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaRule]: ...


@dataclass
class MemorySchemaRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaRule]
    order: list[str]

    def find(self, code: str) -> SchemaRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaRule) -> None:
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

    def list(self) -> list[SchemaRule]:
        out: list[SchemaRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_rule_store() -> SchemaRuleStore:
    return MemorySchemaRuleStore(items={}, order=[])


@dataclass
class CachedSchemaRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaRuleStore
    entries: dict[str, SchemaRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaRule]:
        return self.inner.list()


def new_cached_schema_rule_store(inner: MemorySchemaRuleStore, ttl: int, clock: Clock) -> SchemaRuleStore:
    return CachedSchemaRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaRuleQuery:
    """Selects schema rules. Empty fields match all."""

    category: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaRule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaRule]) -> list[SchemaRule]:
        matched: list[SchemaRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_rules(store: SchemaRuleStore, query: SchemaRuleQuery) -> list[SchemaRule]:
    return query.apply(store.list())


class SchemaRuleAdjuster(Protocol):
    """One step of the schema rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaRule, value: float) -> float: ...


@dataclass
class SchemaRuleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: SchemaRule, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CategorySchemaRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SchemaRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSchemaRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSchemaRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaRuleEngine:
    """Runs the schema rule steps in order and keeps a trace of each."""

    steps: list[SchemaRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaRule) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_rule_engine(flags: Registry) -> SchemaRuleEngine:
    return SchemaRuleEngine(
        steps=[SchemaRuleStartsAtOffsetAdjuster(weight=0.24), CategorySchemaRuleAdjuster(factors={"central": 1.06, "east": 0.91, "online": 1.36}), TieredSchemaRuleAdjuster(bounds=[6373.0, 6512.0, 8963.0, 9086.0], rates=[1.19, 0.81, 0.92, 0.87]), FlaggedSchemaRuleAdjuster(flags=flags, flag="schema-rule-batched", percent=8.3)],
        trace=[],
        floor=2.6,
        ceiling=18620.6,
    )


@dataclass
class SchemaRuleReport:
    """Totals of schema rules by category."""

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


def build_schema_rule_report(title: str, items: list[SchemaRule], clock: Clock) -> SchemaRuleReport:
    groups: dict[str, list[SchemaRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SchemaRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaRuleService:
    """Moves schema rules through their life cycle and keeps a journal of what it did."""

    store: SchemaRuleStore
    validator: SchemaRuleValidator
    clock: Clock
    journal: list[str]
    engine: SchemaRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema rule {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schema_rule_service(store: SchemaRuleStore, clock: Clock, flags: Registry) -> SchemaRuleService:
    return SchemaRuleService(
        store=store,
        validator=default_schema_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_rule_engine(flags),
    )


def schema_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_schema_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_schema_rule(score: float) -> str:
    """Names the band a schema rule score falls in."""
    if score < 29.1:
        return "high"
    if score < 93.5:
        return "critical"
    return "low"


def probe_schema_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
