"""Schema profiles: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.assignment.consumer_lag_exception import ConsumerLagException
from acme_data.domains.streaming.consumer_lag.assignment.tiered_consumer_lag_milestone import (
    tiered_consumer_lag_milestone_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaProfileStatus(StrEnum):
    """Where a schema profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaProfile:
    """A schema profile. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    approved: bool
    margin: float
    currency: str
    watermark: int
    sample_rate: float
    status: SchemaProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaProfileStatus) -> bool:
        match self.status:
            case SchemaProfileStatus.DRAFT:
                match next_:
                    case SchemaProfileStatus.PENDING:
                        return True
                return False
            case SchemaProfileStatus.PENDING:
                match next_:
                    case SchemaProfileStatus.SUSPENDED | SchemaProfileStatus.CLOSED:
                        return True
                return False
            case SchemaProfileStatus.ACTIVE:
                match next_:
                    case SchemaProfileStatus.SUSPENDED | SchemaProfileStatus.CLOSED:
                        return True
                return False
            case SchemaProfileStatus.SUSPENDED:
                return next_ == SchemaProfileStatus.CLOSED
        return False

    def move_to(self, next_: SchemaProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.watermark) - self.margin, 2)

    def copy(self) -> SchemaProfile:
        return SchemaProfile(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            approved=self.approved,
            margin=self.margin,
            currency=self.currency,
            watermark=self.watermark,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_profile(code: str, label: str) -> SchemaProfile:
    """Starts a schema profile in status draft."""
    return SchemaProfile(
        code=code,
        label=label,
        minimum=0.0,
        approved=False,
        margin=0.0,
        currency="",
        watermark=0,
        sample_rate=0.0,
        status=SchemaProfileStatus.DRAFT,
    )


class SchemaProfileRule(Protocol):
    """A rule a schema profile must pass. Check returns its problems, or none."""

    def check(self, item: SchemaProfile) -> list[str]: ...


@dataclass
class SchemaProfileSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SchemaProfile) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class SchemaProfileMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SchemaProfile) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaProfileMarginRangeRule:
    min: float
    max: float

    def check(self, item: SchemaProfile) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaProfileValidator:
    """Runs every rule of a schema profile."""

    rules: list[SchemaProfileRule]

    def validate(self, item: SchemaProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_profile_validator() -> SchemaProfileValidator:
    return SchemaProfileValidator(
        rules=[SchemaProfileSampleRateRangeRule(min=0.4, max=3353.2), SchemaProfileMinimumRangeRule(min=6.5, max=2768.8), SchemaProfileMarginRangeRule(min=9.0, max=2003.0)],
    )


class SchemaProfileStore(Protocol):
    """Keeps schema profiles by code."""

    def find(self, code: str) -> SchemaProfile | None: ...

    def save(self, item: SchemaProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaProfile]: ...


@dataclass
class MemorySchemaProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaProfile]
    order: list[str]

    def find(self, code: str) -> SchemaProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaProfile) -> None:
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

    def list(self) -> list[SchemaProfile]:
        out: list[SchemaProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_profile_store() -> SchemaProfileStore:
    return MemorySchemaProfileStore(items={}, order=[])


@dataclass
class CachedSchemaProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaProfileStore
    entries: dict[str, SchemaProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaProfile]:
        return self.inner.list()


def new_cached_schema_profile_store(inner: MemorySchemaProfileStore, ttl: int, clock: Clock) -> SchemaProfileStore:
    return CachedSchemaProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaProfileQuery:
    """Selects schema profiles. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaProfile]) -> list[SchemaProfile]:
        matched: list[SchemaProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_profiles(store: SchemaProfileStore, query: SchemaProfileQuery) -> list[SchemaProfile]:
    return query.apply(store.list())


class SchemaProfileStep(Protocol):
    """One step of the schema profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaProfile, value: float) -> float: ...


@dataclass
class CapSchemaProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSchemaProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSchemaProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSchemaProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SchemaProfileEngine:
    """Runs the schema profile steps in order and keeps a trace of each."""

    steps: list[SchemaProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaProfile) -> float:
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

    def evaluate_all(self, items: list[SchemaProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_profile_engine(flags: Registry) -> SchemaProfileEngine:
    return SchemaProfileEngine(
        steps=[CapSchemaProfileAdjuster(cap=45743.0), RoundingSchemaProfileAdjuster(step=0.5), FlaggedSchemaProfileAdjuster(flags=flags, flag="schema-profile-capped", percent=9.0), MinimumSchemaProfileAdjuster(minimum=25.3)],
        trace=[],
        floor=0.7,
        ceiling=2473.1,
    )


@dataclass
class SchemaProfileView:
    """How screens and exports show a schema profile."""

    code_text: str
    label_text: str
    minimum: str
    approved_text: str
    margin_text: str
    currency: str
    watermark_text: str
    sample_rate_text: str
    status_label: str


def to_schema_profile_view(item: SchemaProfile) -> SchemaProfileView:
    return SchemaProfileView(
        code_text=item.code,
        label_text=item.label,
        minimum=format(item.minimum, ".2f"),
        approved_text=f"{item.approved}",
        margin_text=format(item.margin, ".2f"),
        currency=truncate(item.currency, 120),
        watermark_text=str(item.watermark),
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_schema_profile_views(items: list[SchemaProfile]) -> list[SchemaProfileView]:
    views: list[SchemaProfileView] = []
    for item in items:
        views.append(to_schema_profile_view(item))
    return views


def sum_schema_profile_view(view: SchemaProfileView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_margin = float(view.margin_text)
    parsed_watermark = int(view.watermark_text)
    return parsed_minimum + parsed_margin + float(parsed_watermark)


@dataclass
class SchemaProfileReport:
    """Totals of schema profiles by label."""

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


def build_schema_profile_report(title: str, items: list[SchemaProfile], clock: Clock) -> SchemaProfileReport:
    groups: dict[str, list[SchemaProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return SchemaProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaProfileService:
    """Moves schema profiles through their life cycle and keeps a journal of what it did."""

    store: SchemaProfileStore
    validator: SchemaProfileValidator
    clock: Clock
    journal: list[str]
    engine: SchemaProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaProfileStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaProfileStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema profile {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_schema_profile_service(store: SchemaProfileStore, clock: Clock, flags: Registry) -> SchemaProfileService:
    return SchemaProfileService(
        store=store,
        validator=default_schema_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_profile_engine(flags),
    )


def normalize_schema_profile_code(code: str) -> str:
    """Puts a schema profile code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def schema_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_schema_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_consumer_lag_exceptions_for_profile(items: list[ConsumerLagException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_schema_profiles_from_exception(items: list[ConsumerLagException]) -> list[SchemaProfile]:
    out: list[SchemaProfile] = []
    for item in items:
        derived = new_schema_profile(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_schema_profile(item: SchemaProfile) -> float:
    return tiered_consumer_lag_milestone_weight(9, True)
