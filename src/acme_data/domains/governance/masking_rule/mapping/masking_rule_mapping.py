"""Masking rule mappings: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.budget.consent_score import ConsentScore, normalize_consent_score_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MaskingRuleMappingStatus(StrEnum):
    """Where a masking rule mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRuleMapping:
    """The record of a masking rule mapping and its current status."""

    code: str
    name: str
    rate: float
    locale: str
    channel: str
    ends_at: int
    checksum: str
    margin: float
    maximum: float
    status: MaskingRuleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleMappingStatus) -> bool:
        match self.status:
            case MaskingRuleMappingStatus.DRAFT:
                return next_ == MaskingRuleMappingStatus.SUSPENDED
            case MaskingRuleMappingStatus.PENDING:
                return next_ == MaskingRuleMappingStatus.CLOSED
            case MaskingRuleMappingStatus.ACTIVE:
                match next_:
                    case MaskingRuleMappingStatus.SUSPENDED:
                        return True
                return False
            case MaskingRuleMappingStatus.SUSPENDED:
                return next_ == MaskingRuleMappingStatus.CLOSED
        return False

    def move_to(self, next_: MaskingRuleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.maximum - self.margin, 2)

    def copy(self) -> MaskingRuleMapping:
        return MaskingRuleMapping(
            code=self.code,
            name=self.name,
            rate=self.rate,
            locale=self.locale,
            channel=self.channel,
            ends_at=self.ends_at,
            checksum=self.checksum,
            margin=self.margin,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_masking_rule_mapping(code: str, name: str) -> MaskingRuleMapping:
    """Starts a masking rule mapping in status draft."""
    return MaskingRuleMapping(
        code=code,
        name=name,
        rate=0.0,
        locale="",
        channel="",
        ends_at=0,
        checksum="",
        margin=0.0,
        maximum=0.0,
        status=MaskingRuleMappingStatus.DRAFT,
    )


class MaskingRuleMappingRule(Protocol):
    """A rule a masking rule mapping must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleMapping) -> list[str]: ...


@dataclass
class MaskingRuleMappingAllowedNameRule:
    allowed: list[str]

    def check(self, item: MaskingRuleMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class MaskingRuleMappingNameLengthRule:
    max_length: int

    def check(self, item: MaskingRuleMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleMappingCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleMappingValidator:
    """Runs every rule of a masking rule mapping."""

    rules: list[MaskingRuleMappingRule]

    def validate(self, item: MaskingRuleMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_mapping_validator() -> MaskingRuleMappingValidator:
    return MaskingRuleMappingValidator(
        rules=[MaskingRuleMappingAllowedNameRule(allowed=["regional", "strict"]), MaskingRuleMappingNameLengthRule(max_length=120), MaskingRuleMappingCodePrefixRule(prefix="Q")],
    )


class MaskingRuleMappingStore(Protocol):
    """Keeps masking rule mappings by code."""

    def find(self, code: str) -> MaskingRuleMapping | None: ...

    def save(self, item: MaskingRuleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleMapping]: ...


@dataclass
class MemoryMaskingRuleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleMapping]
    order: list[str]

    def find(self, code: str) -> MaskingRuleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleMapping) -> None:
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

    def list(self) -> list[MaskingRuleMapping]:
        out: list[MaskingRuleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_mapping_store() -> MaskingRuleMappingStore:
    return MemoryMaskingRuleMappingStore(items={}, order=[])


@dataclass
class CachedMaskingRuleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleMappingStore
    entries: dict[str, MaskingRuleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleMapping]:
        return self.inner.list()


def new_cached_masking_rule_mapping_store(
    inner: MemoryMaskingRuleMappingStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleMappingStore:
    return CachedMaskingRuleMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleMappingQuery:
    """Selects masking rule mappings. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleMapping]) -> list[MaskingRuleMapping]:
        matched: list[MaskingRuleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_mappings(
    store: MaskingRuleMappingStore,
    query: MaskingRuleMappingQuery,
) -> list[MaskingRuleMapping]:
    return query.apply(store.list())


class MaskingRuleMappingStep(Protocol):
    """One step of the masking rule mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleMapping, value: float) -> float: ...


@dataclass
class PercentMaskingRuleMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleMaskingRuleMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: MaskingRuleMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleMappingRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: MaskingRuleMapping, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MaskingRuleMappingEngine:
    """Runs the masking rule mapping steps in order and keeps a trace of each."""

    steps: list[MaskingRuleMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MaskingRuleMapping) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_masking_rule_mapping_engine() -> MaskingRuleMappingEngine:
    return MaskingRuleMappingEngine(
        steps=[PercentMaskingRuleMappingAdjuster(percent=-7.9), LocaleMaskingRuleMappingAdjuster(factors={"west": 0.74, "online": 0.83}), MaskingRuleMappingRateOffsetAdjuster(weight=1.22)],
        trace=[],
        floor=4.9,
        ceiling=13775.9,
    )


@dataclass
class MaskingRuleMappingReport:
    """Totals of masking rule mappings by locale."""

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


def build_masking_rule_mapping_report(
    title: str,
    items: list[MaskingRuleMapping],
    clock: Clock,
) -> MaskingRuleMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MaskingRuleMappingWorkflow:
    """Moves masking rule mappings through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleMappingStore
    validator: MaskingRuleMappingValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleMappingStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleMappingStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule mapping {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_masking_rule_mapping_workflow(store: MaskingRuleMappingStore, clock: Clock) -> MaskingRuleMappingWorkflow:
    return MaskingRuleMappingWorkflow(
        store=store,
        validator=default_masking_rule_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_mapping_engine(),
    )


def normalize_masking_rule_mapping_code(code: str) -> str:
    """Puts a masking rule mapping code in its canonical MRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRM-"):
        return clean
    return f"MRM-{clean.replace(' ', '-')}"


def classify_masking_rule_mapping(score: float) -> str:
    """Names the band a masking rule mapping score falls in."""
    if score < 4.1:
        return "elevated"
    if score < 11.6:
        return "ok"
    if score < 35.4:
        return "watch"
    return "minimal"


def masking_rule_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def masking_rule_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_consent_scores_for_mapping(items: list[ConsentScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_masking_rule_mappings_from_score(items: list[ConsentScore]) -> list[MaskingRuleMapping]:
    out: list[MaskingRuleMapping] = []
    for item in items:
        derived = new_masking_rule_mapping(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_masking_rule_mapping(item: MaskingRuleMapping) -> str:
    return normalize_consent_score_code(item.code)
