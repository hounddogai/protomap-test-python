"""Purpose scores: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.slot.adaptive_masking_rule_slot import (
    AdaptiveMaskingRuleSlot,
    adaptive_masking_rule_slot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class PurposeScoreStatus(StrEnum):
    """Where a purpose score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PurposeScore:
    """A purpose score as the purpose team keeps it."""

    code: str
    name: str
    window_days: int
    country: str
    floor_value: float
    attributes: dict[str, str]
    tags: list[str]
    status: PurposeScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PurposeScoreStatus) -> bool:
        match self.status:
            case PurposeScoreStatus.PROPOSED:
                match next_:
                    case PurposeScoreStatus.APPROVED | PurposeScoreStatus.WITHDRAWN:
                        return True
                return False
            case PurposeScoreStatus.APPROVED:
                return next_ == PurposeScoreStatus.REJECTED or next_ == PurposeScoreStatus.WITHDRAWN
            case PurposeScoreStatus.REJECTED:
                return next_ == PurposeScoreStatus.WITHDRAWN
        return False

    def move_to(self, next_: PurposeScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.floor_value - float(self.window_days), 2)

    def copy(self) -> PurposeScore:
        return PurposeScore(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            country=self.country,
            floor_value=self.floor_value,
            attributes=self.attributes,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_purpose_score(code: str, name: str) -> PurposeScore:
    """Starts a purpose score in status proposed."""
    return PurposeScore(
        code=code,
        name=name,
        window_days=0,
        country="",
        floor_value=0.0,
        attributes={},
        tags=[],
        status=PurposeScoreStatus.PROPOSED,
    )


class PurposeScoreRule(Protocol):
    """A rule a purpose score must pass. Check returns its problems, or none."""

    def check(self, item: PurposeScore) -> list[str]: ...


@dataclass
class PurposeScoreCountryLengthRule:
    max_length: int

    def check(self, item: PurposeScore) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeScoreCodeLengthRule:
    max_length: int

    def check(self, item: PurposeScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeScoreCodePrefixRule:
    prefix: str

    def check(self, item: PurposeScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeScoreTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PurposeScore) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PurposeScoreRequiredCountryRule:
    message: str

    def check(self, item: PurposeScore) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeScoreValidator:
    """Runs every rule of a purpose score."""

    rules: list[PurposeScoreRule]

    def validate(self, item: PurposeScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_score_validator() -> PurposeScoreValidator:
    return PurposeScoreValidator(
        rules=[PurposeScoreCountryLengthRule(max_length=120), PurposeScoreCodeLengthRule(max_length=3600), PurposeScoreCodePrefixRule(prefix="REF"), PurposeScoreTagsLimitRule(max_count=1000, banned=["capped", "manual"]), PurposeScoreRequiredCountryRule(message="purpose score needs a value")],
    )


class PurposeScoreStore(Protocol):
    """Keeps purpose scores by code."""

    def find(self, code: str) -> PurposeScore | None: ...

    def save(self, item: PurposeScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeScore]: ...


@dataclass
class MemoryPurposeScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeScore]
    order: list[str]

    def find(self, code: str) -> PurposeScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeScore) -> None:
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

    def list(self) -> list[PurposeScore]:
        out: list[PurposeScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_score_store() -> PurposeScoreStore:
    return MemoryPurposeScoreStore(items={}, order=[])


@dataclass
class CachedPurposeScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeScoreStore
    entries: dict[str, PurposeScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeScore]:
        return self.inner.list()


def new_cached_purpose_score_store(inner: MemoryPurposeScoreStore, ttl: int, clock: Clock) -> PurposeScoreStore:
    return CachedPurposeScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeScoreQuery:
    """Selects purpose scores. Empty fields match all."""

    country: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeScore) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeScore]) -> list[PurposeScore]:
        matched: list[PurposeScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_scores(store: PurposeScoreStore, query: PurposeScoreQuery) -> list[PurposeScore]:
    return query.apply(store.list())


class PurposeScoreModifier(Protocol):
    """One step of the purpose score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeScore, value: float) -> float: ...


@dataclass
class CountryPurposeScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PurposeScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPurposeScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPurposeScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPurposeScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPurposeScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeScoreEngine:
    """Runs the purpose score steps in order and keeps a trace of each."""

    steps: list[PurposeScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PurposeScore) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_purpose_score_engine() -> PurposeScoreEngine:
    return PurposeScoreEngine(
        steps=[CountryPurposeScoreAdjuster(factors={"east": 0.7, "north": 1.21}), CapPurposeScoreAdjuster(cap=45601.0), TieredPurposeScoreAdjuster(bounds=[361.0, 1624.0, 7676.0], rates=[1.19, 0.93, 0.86]), MinimumPurposeScoreAdjuster(minimum=35.3), PercentPurposeScoreAdjuster(percent=-6.1)],
        trace=[],
        floor=2.7,
        ceiling=56795.7,
    )


@dataclass
class PurposeScoreView:
    """How screens and exports show a purpose score."""

    code: str
    name: str
    window_days: str
    country: str
    floor_value: str
    status_label: str


def to_purpose_score_view(item: PurposeScore) -> PurposeScoreView:
    return PurposeScoreView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 120),
        window_days=str(item.window_days),
        country=item.country,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_score_views(items: list[PurposeScore]) -> list[PurposeScoreView]:
    views: list[PurposeScoreView] = []
    for item in items:
        views.append(to_purpose_score_view(item))
    return views


def sum_purpose_score_view(view: PurposeScoreView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_window_days) + parsed_floor_value


def purpose_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_purpose_score_code(code: str) -> str:
    """Puts a purpose score code in its canonical PS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PS-"):
        return clean
    return f"PS-{clean.replace(' ', '-')}"


def summarize_adaptive_masking_rule_slots_for_score(items: list[AdaptiveMaskingRuleSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_purpose_scores_from_slot(items: list[AdaptiveMaskingRuleSlot]) -> list[PurposeScore]:
    out: list[PurposeScore] = []
    for item in items:
        derived = new_purpose_score(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_purpose_score(item: PurposeScore) -> float:
    return adaptive_masking_rule_slot_weight(5, True)
