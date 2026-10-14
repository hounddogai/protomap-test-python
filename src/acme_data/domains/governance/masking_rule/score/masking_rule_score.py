"""Masking rule scores: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.agreement.consent_agreement import normalize_consent_agreement_code
from acme_data.domains.governance.consent.agreement.fallback_consent_schedule import FallbackConsentSchedule
from acme_data.domains.governance.retention.forecast.retention_mapping import (
    RetentionMapping,
    normalize_retention_mapping_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class MaskingRuleScoreStatus(StrEnum):
    """Where a masking rule score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRuleScore:
    """A masking rule score as the masking rule team keeps it."""

    code: str
    name: str
    column: str
    updated_at: int
    job_id: str
    dataset_id: str
    starts_at: int
    schema_version: int
    status: MaskingRuleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleScoreStatus) -> bool:
        match self.status:
            case MaskingRuleScoreStatus.DRAFT:
                match next_:
                    case MaskingRuleScoreStatus.PENDING | MaskingRuleScoreStatus.ACTIVE:
                        return True
                return False
            case MaskingRuleScoreStatus.PENDING:
                return next_ == MaskingRuleScoreStatus.ACTIVE or next_ == MaskingRuleScoreStatus.CLOSED
            case MaskingRuleScoreStatus.ACTIVE:
                return next_ == MaskingRuleScoreStatus.SUSPENDED or next_ == MaskingRuleScoreStatus.CLOSED
            case MaskingRuleScoreStatus.SUSPENDED:
                match next_:
                    case MaskingRuleScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(float(self.starts_at) - float(self.updated_at), 2)

    def copy(self) -> MaskingRuleScore:
        return MaskingRuleScore(
            code=self.code,
            name=self.name,
            column=self.column,
            updated_at=self.updated_at,
            job_id=self.job_id,
            dataset_id=self.dataset_id,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_masking_rule_score(code: str, name: str) -> MaskingRuleScore:
    """Starts a masking rule score in status draft."""
    return MaskingRuleScore(
        code=code,
        name=name,
        column="",
        updated_at=0,
        job_id="",
        dataset_id="",
        starts_at=0,
        schema_version=0,
        status=MaskingRuleScoreStatus.DRAFT,
    )


class MaskingRuleScoreRule(Protocol):
    """A rule a masking rule score must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleScore) -> list[str]: ...


@dataclass
class MaskingRuleScoreAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: MaskingRuleScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is blocked"]
        return []


@dataclass
class MaskingRuleScoreColumnLengthRule:
    max_length: int

    def check(self, item: MaskingRuleScore) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleScoreCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleScoreSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleScore) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleScoreStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleScore) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleScoreValidator:
    """Runs every rule of a masking rule score."""

    rules: list[MaskingRuleScoreRule]

    def validate(self, item: MaskingRuleScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_score_validator() -> MaskingRuleScoreValidator:
    return MaskingRuleScoreValidator(
        rules=[MaskingRuleScoreAllowedJobIdRule(allowed=["weighted", "seasonal"]), MaskingRuleScoreColumnLengthRule(max_length=3600), MaskingRuleScoreCodePrefixRule(prefix="ACM"), MaskingRuleScoreSchemaVersionRangeRule(min=80, max=1000), MaskingRuleScoreStartsAtRangeRule(min=64, max=255)],
    )


class MaskingRuleScoreStore(Protocol):
    """Keeps masking rule scores by code."""

    def find(self, code: str) -> MaskingRuleScore | None: ...

    def save(self, item: MaskingRuleScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleScore]: ...


@dataclass
class MemoryMaskingRuleScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleScore]
    order: list[str]

    def find(self, code: str) -> MaskingRuleScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleScore) -> None:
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

    def list(self) -> list[MaskingRuleScore]:
        out: list[MaskingRuleScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_score_store() -> MaskingRuleScoreStore:
    return MemoryMaskingRuleScoreStore(items={}, order=[])


@dataclass
class CachedMaskingRuleScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleScoreStore
    entries: dict[str, MaskingRuleScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleScore]:
        return self.inner.list()


def new_cached_masking_rule_score_store(
    inner: MemoryMaskingRuleScoreStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleScoreStore:
    return CachedMaskingRuleScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleScoreQuery:
    """Selects masking rule scores. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleScore]) -> list[MaskingRuleScore]:
        matched: list[MaskingRuleScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_scores(store: MaskingRuleScoreStore, query: MaskingRuleScoreQuery) -> list[MaskingRuleScore]:
    return query.apply(store.list())


class MaskingRuleScoreAdjuster(Protocol):
    """One step of the masking rule score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleScore, value: float) -> float: ...


@dataclass
class MaskingRuleScoreUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: MaskingRuleScore, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapMaskingRuleScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameMaskingRuleScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MaskingRuleScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMaskingRuleScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingMaskingRuleScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMaskingRuleScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MaskingRuleScoreEngine:
    """Runs the masking rule score steps in order and keeps a trace of each."""

    steps: list[MaskingRuleScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MaskingRuleScore) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_masking_rule_score_engine() -> MaskingRuleScoreEngine:
    return MaskingRuleScoreEngine(
        steps=[MaskingRuleScoreUpdatedAtOffsetAdjuster(weight=1.32), CapMaskingRuleScoreAdjuster(cap=44677.0), NameMaskingRuleScoreAdjuster(factors={"retail": 1.06, "south": 0.97}), MinimumMaskingRuleScoreAdjuster(minimum=6.2), RoundingMaskingRuleScoreAdjuster(step=0.05), TieredMaskingRuleScoreAdjuster(bounds=[8168.0, 8517.0, 9923.0], rates=[1.07, 1.18, 0.85])],
        trace=[],
        floor=3.6,
        ceiling=82232.7,
    )


@dataclass
class MaskingRuleScoreView:
    """How screens and exports show a masking rule score."""

    code: str
    name: str
    column_text: str
    updated_at: str
    job_id_text: str
    dataset_id: str
    starts_at: str
    schema_version: str
    status_label: str


def to_masking_rule_score_view(item: MaskingRuleScore) -> MaskingRuleScoreView:
    return MaskingRuleScoreView(
        code=truncate(item.code, 120),
        name=item.name,
        column_text=item.column,
        updated_at=str(item.updated_at),
        job_id_text=item.job_id,
        dataset_id=item.dataset_id,
        starts_at=str(item.starts_at),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_score_views(items: list[MaskingRuleScore]) -> list[MaskingRuleScoreView]:
    views: list[MaskingRuleScoreView] = []
    for item in items:
        views.append(to_masking_rule_score_view(item))
    return views


def sum_masking_rule_score_view(view: MaskingRuleScoreView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_starts_at = int(view.starts_at)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_updated_at) + float(parsed_starts_at) + float(parsed_schema_version)


@dataclass
class MaskingRuleScoreDesk:
    """Moves masking rule scores through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleScoreStore
    validator: MaskingRuleScoreValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule score {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleScoreStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleScoreStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule score {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_masking_rule_score_desk(store: MaskingRuleScoreStore, clock: Clock) -> MaskingRuleScoreDesk:
    return MaskingRuleScoreDesk(
        store=store,
        validator=default_masking_rule_score_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_score_engine(),
    )


def classify_masking_rule_score(score: float) -> str:
    """Names the band a masking rule score score falls in."""
    if score < 61.1:
        return "medium"
    if score < 78.9:
        return "minimal"
    return "ok"


def masking_rule_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_consent_schedules_for_score(items: list[FallbackConsentSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_masking_rule_scores_from_schedule(items: list[FallbackConsentSchedule]) -> list[MaskingRuleScore]:
    out: list[MaskingRuleScore] = []
    for item in items:
        derived = new_masking_rule_score(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_masking_rule_score_extra(item: MaskingRuleScore) -> str:
    return normalize_consent_agreement_code(item.code)


def summarize_retention_mappings_for_score(items: list[RetentionMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_masking_rule_scores_from_mapping(items: list[RetentionMapping]) -> list[MaskingRuleScore]:
    out: list[MaskingRuleScore] = []
    for item in items:
        derived = new_masking_rule_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_masking_rule_score(item: MaskingRuleScore) -> str:
    return normalize_retention_mapping_code(item.code)
