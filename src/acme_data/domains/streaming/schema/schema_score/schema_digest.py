"""Schema digests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaDigestStatus(StrEnum):
    """Where a schema digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SchemaDigest:
    """The record of a schema digest and its current status."""

    code: str
    title: str
    checksum: str
    updated_at: int
    discount: float
    model_id: str
    status: SchemaDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SchemaDigestStatus) -> bool:
        match self.status:
            case SchemaDigestStatus.PLANNED:
                match next_:
                    case SchemaDigestStatus.COMPLETED:
                        return True
                return False
            case SchemaDigestStatus.SCHEDULED:
                return next_ == SchemaDigestStatus.IN_PROGRESS
            case SchemaDigestStatus.IN_PROGRESS:
                match next_:
                    case SchemaDigestStatus.COMPLETED:
                        return True
                return False
            case SchemaDigestStatus.COMPLETED:
                return next_ == SchemaDigestStatus.CANCELLED
        return False

    def move_to(self, next_: SchemaDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'schema digest'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.updated_at) - self.discount, 2)

    def copy(self) -> SchemaDigest:
        return SchemaDigest(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            updated_at=self.updated_at,
            discount=self.discount,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schema_digest(code: str, title: str) -> SchemaDigest:
    """Starts a schema digest in status planned."""
    return SchemaDigest(
        code=code,
        title=title,
        checksum="",
        updated_at=0,
        discount=0.0,
        model_id="",
        status=SchemaDigestStatus.PLANNED,
    )


class SchemaDigestRule(Protocol):
    """A rule a schema digest must pass. Check returns its problems, or none."""

    def check(self, item: SchemaDigest) -> list[str]: ...


@dataclass
class SchemaDigestTitleLengthRule:
    max_length: int

    def check(self, item: SchemaDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaDigestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SchemaDigest) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaDigestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SchemaDigest) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaDigestChecksumLengthRule:
    max_length: int

    def check(self, item: SchemaDigest) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaDigestRequiredTitleRule:
    message: str

    def check(self, item: SchemaDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaDigestRequiredModelIdRule:
    message: str

    def check(self, item: SchemaDigest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaDigestValidator:
    """Runs every rule of a schema digest."""

    rules: list[SchemaDigestRule]

    def validate(self, item: SchemaDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_digest_validator() -> SchemaDigestValidator:
    return SchemaDigestValidator(
        rules=[SchemaDigestTitleLengthRule(max_length=16), SchemaDigestUpdatedAtRangeRule(min=32, max=86400), SchemaDigestDiscountRangeRule(min=8.8, max=596.5), SchemaDigestChecksumLengthRule(max_length=80), SchemaDigestRequiredTitleRule(message="schema digest needs this field"), SchemaDigestRequiredModelIdRule(message="schema digest needs a value")],
    )


class SchemaDigestStore(Protocol):
    """Keeps schema digests by code."""

    def find(self, code: str) -> SchemaDigest | None: ...

    def save(self, item: SchemaDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaDigest]: ...


@dataclass
class MemorySchemaDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaDigest]
    order: list[str]

    def find(self, code: str) -> SchemaDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaDigest) -> None:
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

    def list(self) -> list[SchemaDigest]:
        out: list[SchemaDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_digest_store() -> SchemaDigestStore:
    return MemorySchemaDigestStore(items={}, order=[])


@dataclass
class CachedSchemaDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaDigestStore
    entries: dict[str, SchemaDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaDigest]:
        return self.inner.list()


def new_cached_schema_digest_store(inner: MemorySchemaDigestStore, ttl: int, clock: Clock) -> SchemaDigestStore:
    return CachedSchemaDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaDigestQuery:
    """Selects schema digests. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaDigest]) -> list[SchemaDigest]:
        matched: list[SchemaDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_digests(store: SchemaDigestStore, query: SchemaDigestQuery) -> list[SchemaDigest]:
    return query.apply(store.list())


class SchemaDigestModifier(Protocol):
    """One step of the schema digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaDigest, value: float) -> float: ...


@dataclass
class PercentSchemaDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSchemaDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSchemaDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSchemaDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSchemaDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SchemaDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchemaDigestEngine:
    """Runs the schema digest steps in order and keeps a trace of each."""

    steps: list[SchemaDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaDigest) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_digest_engine(flags: Registry) -> SchemaDigestEngine:
    return SchemaDigestEngine(
        steps=[PercentSchemaDigestAdjuster(percent=-16.2), RoundingSchemaDigestAdjuster(step=5.0), TieredSchemaDigestAdjuster(bounds=[1916.0, 3796.0, 6143.0, 7269.0], rates=[0.9, 0.82, 0.82, 1.06]), FlaggedSchemaDigestAdjuster(flags=flags, flag="schema-digest-capped", percent=3.0), TitleSchemaDigestAdjuster(factors={"south": 1.39, "central": 1.21})],
        trace=[],
        floor=2.3,
        ceiling=42956.2,
    )


@dataclass
class SchemaDigestView:
    """How screens and exports show a schema digest."""

    code_text: str
    title_text: str
    checksum: str
    updated_at: str
    discount_text: str
    model_id: str
    status_label: str


def to_schema_digest_view(item: SchemaDigest) -> SchemaDigestView:
    return SchemaDigestView(
        code_text=item.code,
        title_text=item.title,
        checksum=truncate(item.checksum, 120),
        updated_at=str(item.updated_at),
        discount_text=format(item.discount, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_schema_digest_views(items: list[SchemaDigest]) -> list[SchemaDigestView]:
    views: list[SchemaDigestView] = []
    for item in items:
        views.append(to_schema_digest_view(item))
    return views


def sum_schema_digest_view(view: SchemaDigestView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_discount = float(view.discount_text)
    return float(parsed_updated_at) + parsed_discount


@dataclass
class SchemaDigestReport:
    """Totals of schema digests by title."""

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


def build_schema_digest_report(title: str, items: list[SchemaDigest], clock: Clock) -> SchemaDigestReport:
    groups: dict[str, list[SchemaDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return SchemaDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaDigestDesk:
    """Moves schema digests through their life cycle and keeps a journal of what it did."""

    store: SchemaDigestStore
    validator: SchemaDigestValidator
    clock: Clock
    journal: list[str]
    engine: SchemaDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaDigestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaDigestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema digest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schema_digest_desk(store: SchemaDigestStore, clock: Clock, flags: Registry) -> SchemaDigestDesk:
    return SchemaDigestDesk(
        store=store,
        validator=default_schema_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_digest_engine(flags),
    )


def probe_schema_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_schema_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
