"""Rule set records: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.baseline.rule_set_allocation import RuleSetAllocation
from acme_data.domains.quality.rule_set.baseline.rule_set_budget import normalize_rule_set_budget_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class RuleSetRecordStatus(StrEnum):
    """Where a rule set record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetRecord:
    """The record of a rule set record and its current status."""

    code: str
    name: str
    country: str
    quantity: int
    revision: int
    grace_days: int
    limit: int
    channel: str
    owner_id: str
    reviewer: str
    status: RuleSetRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetRecordStatus) -> bool:
        match self.status:
            case RuleSetRecordStatus.OPEN:
                match next_:
                    case RuleSetRecordStatus.RESOLVED:
                        return True
                return False
            case RuleSetRecordStatus.IN_REVIEW:
                return next_ == RuleSetRecordStatus.REOPENED or next_ == RuleSetRecordStatus.ARCHIVED
            case RuleSetRecordStatus.RESOLVED:
                match next_:
                    case RuleSetRecordStatus.ARCHIVED:
                        return True
                return False
            case RuleSetRecordStatus.REOPENED:
                match next_:
                    case RuleSetRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.quantity) + float(self.limit), 2)

    def copy(self) -> RuleSetRecord:
        return RuleSetRecord(
            code=self.code,
            name=self.name,
            country=self.country,
            quantity=self.quantity,
            revision=self.revision,
            grace_days=self.grace_days,
            limit=self.limit,
            channel=self.channel,
            owner_id=self.owner_id,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rule_set_record(code: str, name: str) -> RuleSetRecord:
    """Starts a rule set record in status open."""
    return RuleSetRecord(
        code=code,
        name=name,
        country="",
        quantity=0,
        revision=0,
        grace_days=0,
        limit=0,
        channel="",
        owner_id="",
        reviewer="",
        status=RuleSetRecordStatus.OPEN,
    )


class RuleSetRecordRule(Protocol):
    """A rule a rule set record must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetRecord) -> list[str]: ...


@dataclass
class RuleSetRecordChannelLengthRule:
    max_length: int

    def check(self, item: RuleSetRecord) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetRecordNameLengthRule:
    max_length: int

    def check(self, item: RuleSetRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetRecordLimitRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetRecord) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RuleSetRecordAllowedNameRule:
    allowed: list[str]

    def check(self, item: RuleSetRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class RuleSetRecordValidator:
    """Runs every rule of a rule set record."""

    rules: list[RuleSetRecordRule]

    def validate(self, item: RuleSetRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_record_validator() -> RuleSetRecordValidator:
    return RuleSetRecordValidator(
        rules=[RuleSetRecordChannelLengthRule(max_length=120), RuleSetRecordNameLengthRule(max_length=16), RuleSetRecordLimitRangeRule(min=120, max=86400), RuleSetRecordAllowedNameRule(allowed=["rolling", "fallback"])],
    )


class RuleSetRecordStore(Protocol):
    """Keeps rule set records by code."""

    def find(self, code: str) -> RuleSetRecord | None: ...

    def save(self, item: RuleSetRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetRecord]: ...


@dataclass
class MemoryRuleSetRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetRecord]
    order: list[str]

    def find(self, code: str) -> RuleSetRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetRecord) -> None:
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

    def list(self) -> list[RuleSetRecord]:
        out: list[RuleSetRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_record_store() -> RuleSetRecordStore:
    return MemoryRuleSetRecordStore(items={}, order=[])


@dataclass
class CachedRuleSetRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetRecordStore
    entries: dict[str, RuleSetRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetRecord]:
        return self.inner.list()


def new_cached_rule_set_record_store(inner: MemoryRuleSetRecordStore, ttl: int, clock: Clock) -> RuleSetRecordStore:
    return CachedRuleSetRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetRecordQuery:
    """Selects rule set records. Empty fields match all."""

    country: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetRecord) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetRecord]) -> list[RuleSetRecord]:
        matched: list[RuleSetRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_records(store: RuleSetRecordStore, query: RuleSetRecordQuery) -> list[RuleSetRecord]:
    return query.apply(store.list())


class RuleSetRecordAdjuster(Protocol):
    """One step of the rule set record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetRecord, value: float) -> float: ...


@dataclass
class TieredRuleSetRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryRuleSetRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RuleSetRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetRecordQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: RuleSetRecord, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedRuleSetRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRuleSetRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RuleSetRecordEngine:
    """Runs the rule set record steps in order and keeps a trace of each."""

    steps: list[RuleSetRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetRecord) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_record_engine(flags: Registry) -> RuleSetRecordEngine:
    return RuleSetRecordEngine(
        steps=[TieredRuleSetRecordAdjuster(bounds=[3594.0, 7179.0], rates=[1.04, 0.88]), CountryRuleSetRecordAdjuster(factors={"retail": 0.89, "online": 1.24, "south": 1.19}), RuleSetRecordQuantityOffsetAdjuster(weight=0.62), FlaggedRuleSetRecordAdjuster(flags=flags, flag="rule-set-record-manual", percent=1.6), CapRuleSetRecordAdjuster(cap=19922.0)],
        trace=[],
        floor=2.5,
        ceiling=32866.8,
    )


@dataclass
class RuleSetRecordView:
    """How screens and exports show a rule set record."""

    code: str
    name: str
    country: str
    quantity: str
    revision_text: str
    grace_days: str
    limit: str
    channel_text: str
    owner_id: str
    reviewer_text: str
    status_label: str


def to_rule_set_record_view(item: RuleSetRecord) -> RuleSetRecordView:
    return RuleSetRecordView(
        code=item.code,
        name=item.name,
        country=truncate(item.country, 64),
        quantity=str(item.quantity),
        revision_text=str(item.revision),
        grace_days=str(item.grace_days),
        limit=str(item.limit),
        channel_text=truncate(item.channel, 40),
        owner_id=truncate(item.owner_id, 64),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_record_views(items: list[RuleSetRecord]) -> list[RuleSetRecordView]:
    views: list[RuleSetRecordView] = []
    for item in items:
        views.append(to_rule_set_record_view(item))
    return views


def sum_rule_set_record_view(view: RuleSetRecordView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_revision = int(view.revision_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_quantity) + float(parsed_revision) + float(parsed_grace_days)


@dataclass
class RuleSetRecordManager:
    """Moves rule set records through their life cycle and keeps a journal of what it did."""

    store: RuleSetRecordStore
    validator: RuleSetRecordValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set record {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetRecordStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetRecordStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set record {code} not found")
        result = self.engine.evaluate(item)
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


def new_rule_set_record_manager(store: RuleSetRecordStore, clock: Clock, flags: Registry) -> RuleSetRecordManager:
    return RuleSetRecordManager(
        store=store,
        validator=default_rule_set_record_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_record_engine(flags),
    )


def rule_set_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89691.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89691.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rule_set_record_code(code: str) -> str:
    """Puts a rule set record code in its canonical RSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSR-"):
        return clean
    return f"RSR-{clean.replace(' ', '-')}"


def classify_rule_set_record(score: float) -> str:
    """Names the band a rule set record score falls in."""
    if score < 11.6:
        return "low"
    if score < 24.8:
        return "elevated"
    if score < 70.9:
        return "watch"
    if score < 79.8:
        return "medium"
    return "critical"


def rule_set_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rule_set_allocations_for_record(items: list[RuleSetAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_rule_set_records_from_allocation(items: list[RuleSetAllocation]) -> list[RuleSetRecord]:
    out: list[RuleSetRecord] = []
    for item in items:
        derived = new_rule_set_record(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_rule_set_record(item: RuleSetRecord) -> str:
    return normalize_rule_set_budget_code(item.code)
