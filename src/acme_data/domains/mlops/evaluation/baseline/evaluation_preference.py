"""Evaluation preferences: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.notice.feature_view_notice import (
    FeatureViewNotice,
    classify_feature_view_notice,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class EvaluationPreferenceStatus(StrEnum):
    """Where a evaluation preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationPreference:
    """One evaluation preference, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    expires_at: int
    contact_email: str
    region: str
    partition: str
    status: EvaluationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationPreferenceStatus) -> bool:
        match self.status:
            case EvaluationPreferenceStatus.NEW:
                return next_ == EvaluationPreferenceStatus.RUNNING or next_ == EvaluationPreferenceStatus.DONE
            case EvaluationPreferenceStatus.QUEUED:
                match next_:
                    case EvaluationPreferenceStatus.DONE:
                        return True
                return False
            case EvaluationPreferenceStatus.RUNNING:
                match next_:
                    case EvaluationPreferenceStatus.DONE | EvaluationPreferenceStatus.FAILED:
                        return True
                return False
            case EvaluationPreferenceStatus.DONE:
                match next_:
                    case EvaluationPreferenceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> EvaluationPreference:
        return EvaluationPreference(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            contact_email=self.contact_email,
            region=self.region,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_evaluation_preference(code: str, title: str) -> EvaluationPreference:
    """Starts a evaluation preference in status new."""
    return EvaluationPreference(
        code=code,
        title=title,
        dataset_id="",
        expires_at=0,
        contact_email="",
        region="",
        partition="",
        status=EvaluationPreferenceStatus.NEW,
    )


class EvaluationPreferenceRule(Protocol):
    """A rule a evaluation preference must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationPreference) -> list[str]: ...


@dataclass
class EvaluationPreferenceAllowedRegionRule:
    allowed: list[str]

    def check(self, item: EvaluationPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is missing"]
        return []


@dataclass
class EvaluationPreferenceRequiredCodeRule:
    message: str

    def check(self, item: EvaluationPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationPreferenceDatasetIdLengthRule:
    max_length: int

    def check(self, item: EvaluationPreference) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationPreferenceRequiredContactEmailRule:
    message: str

    def check(self, item: EvaluationPreference) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationPreferenceRequiredTitleRule:
    message: str

    def check(self, item: EvaluationPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationPreferenceValidator:
    """Runs every rule of a evaluation preference."""

    rules: list[EvaluationPreferenceRule]

    def validate(self, item: EvaluationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_preference_validator() -> EvaluationPreferenceValidator:
    return EvaluationPreferenceValidator(
        rules=[EvaluationPreferenceAllowedRegionRule(allowed=["weighted", "weighted", "weighted"]), EvaluationPreferenceRequiredCodeRule(message="evaluation preference needs an entry"), EvaluationPreferenceCodePrefixRule(prefix="X"), EvaluationPreferenceDatasetIdLengthRule(max_length=1000), EvaluationPreferenceRequiredContactEmailRule(message="evaluation preference needs this field"), EvaluationPreferenceRequiredTitleRule(message="evaluation preference needs this field")],
    )


class EvaluationPreferenceStore(Protocol):
    """Keeps evaluation preferences by code."""

    def find(self, code: str) -> EvaluationPreference | None: ...

    def save(self, item: EvaluationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationPreference]: ...


@dataclass
class MemoryEvaluationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationPreference]
    order: list[str]

    def find(self, code: str) -> EvaluationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationPreference) -> None:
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

    def list(self) -> list[EvaluationPreference]:
        out: list[EvaluationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_preference_store() -> EvaluationPreferenceStore:
    return MemoryEvaluationPreferenceStore(items={}, order=[])


@dataclass
class CachedEvaluationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationPreferenceStore
    entries: dict[str, EvaluationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationPreference]:
        return self.inner.list()


def new_cached_evaluation_preference_store(
    inner: MemoryEvaluationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> EvaluationPreferenceStore:
    return CachedEvaluationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationPreferenceQuery:
    """Selects evaluation preferences. Empty fields match all."""

    region: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationPreference) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationPreference]) -> list[EvaluationPreference]:
        matched: list[EvaluationPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_preferences(
    store: EvaluationPreferenceStore,
    query: EvaluationPreferenceQuery,
) -> list[EvaluationPreference]:
    return query.apply(store.list())


class EvaluationPreferenceFactor(Protocol):
    """One step of the evaluation preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationPreference, value: float) -> float: ...


@dataclass
class TieredEvaluationPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class EvaluationPreferenceExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: EvaluationPreference, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class RoundingEvaluationPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumEvaluationPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapEvaluationPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class EvaluationPreferenceEngine:
    """Runs the evaluation preference steps in order and keeps a trace of each."""

    steps: list[EvaluationPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: EvaluationPreference) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_evaluation_preference_engine() -> EvaluationPreferenceEngine:
    return EvaluationPreferenceEngine(
        steps=[TieredEvaluationPreferenceAdjuster(bounds=[989.0, 5753.0, 6934.0], rates=[1.09, 1.11, 0.95]), EvaluationPreferenceExpiresAtOffsetAdjuster(weight=0.74), RoundingEvaluationPreferenceAdjuster(step=0.1), MinimumEvaluationPreferenceAdjuster(minimum=13.3), CapEvaluationPreferenceAdjuster(cap=5263.0)],
        trace=[],
        floor=1.6,
        ceiling=18981.7,
    )


@dataclass
class EvaluationPreferenceView:
    """How screens and exports show a evaluation preference."""

    code_text: str
    title_text: str
    dataset_id: str
    expires_at: str
    contact_email: str
    region_text: str
    partition_text: str
    status_label: str


def to_evaluation_preference_view(item: EvaluationPreference) -> EvaluationPreferenceView:
    return EvaluationPreferenceView(
        code_text=item.code,
        title_text=item.title,
        dataset_id=item.dataset_id,
        expires_at=str(item.expires_at),
        contact_email=item.contact_email,
        region_text=item.region,
        partition_text=truncate(item.partition, 120),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_preference_views(items: list[EvaluationPreference]) -> list[EvaluationPreferenceView]:
    views: list[EvaluationPreferenceView] = []
    for item in items:
        views.append(to_evaluation_preference_view(item))
    return views


def sum_evaluation_preference_view(view: EvaluationPreferenceView) -> float:
    parsed_expires_at = int(view.expires_at)
    return float(parsed_expires_at)


def normalize_evaluation_preference_code(code: str) -> str:
    """Puts a evaluation preference code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def evaluation_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def evaluation_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12803.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12803.0:
            break
        spent += amount
        accepted += 1
    return accepted


def evaluation_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_feature_view_notices_for_preference(items: list[FeatureViewNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_evaluation_preferences_from_notice(items: list[FeatureViewNotice]) -> list[EvaluationPreference]:
    out: list[EvaluationPreference] = []
    for item in items:
        derived = new_evaluation_preference(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_evaluation_preference(item: EvaluationPreference) -> str:
    return classify_feature_view_notice(item.measured_value())
