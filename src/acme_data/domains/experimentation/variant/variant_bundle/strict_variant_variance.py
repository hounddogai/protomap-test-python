"""Strict variant variances: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.rule.fallback_analysis_estimate import (
    normalize_fallback_analysis_estimate_code,
)
from acme_data.domains.experimentation.analysis.rule.fallback_analysis_threshold import FallbackAnalysisThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictVariantVarianceStatus(StrEnum):
    """Where a strict variant variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictVariantVariance:
    """A strict variant variance. Its code is unique within a tenant."""

    code: str
    title: str
    margin: float
    window_days: int
    owner_id: str
    status: StrictVariantVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictVariantVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictVariantVarianceStatus) -> bool:
        match self.status:
            case StrictVariantVarianceStatus.IDLE:
                match next_:
                    case StrictVariantVarianceStatus.READY:
                        return True
                return False
            case StrictVariantVarianceStatus.WARMING:
                match next_:
                    case StrictVariantVarianceStatus.DRAINING | StrictVariantVarianceStatus.STOPPED:
                        return True
                return False
            case StrictVariantVarianceStatus.READY:
                return next_ == StrictVariantVarianceStatus.DRAINING or next_ == StrictVariantVarianceStatus.STOPPED
            case StrictVariantVarianceStatus.DRAINING:
                match next_:
                    case StrictVariantVarianceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictVariantVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict variant variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict variant variance'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.window_days) * self.margin, 2)

    def copy(self) -> StrictVariantVariance:
        return StrictVariantVariance(
            code=self.code,
            title=self.title,
            margin=self.margin,
            window_days=self.window_days,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_variant_variance(code: str, title: str) -> StrictVariantVariance:
    """Starts a strict variant variance in status idle."""
    return StrictVariantVariance(
        code=code,
        title=title,
        margin=0.0,
        window_days=0,
        owner_id="",
        status=StrictVariantVarianceStatus.IDLE,
    )


class StrictVariantVarianceRule(Protocol):
    """A rule a strict variant variance must pass. Check returns its problems, or none."""

    def check(self, item: StrictVariantVariance) -> list[str]: ...


@dataclass
class StrictVariantVarianceMarginRangeRule:
    min: float
    max: float

    def check(self, item: StrictVariantVariance) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StrictVariantVarianceRequiredCodeRule:
    message: str

    def check(self, item: StrictVariantVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantVarianceCodeLengthRule:
    max_length: int

    def check(self, item: StrictVariantVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictVariantVarianceAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: StrictVariantVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is unknown"]
        return []


@dataclass
class StrictVariantVarianceRequiredTitleRule:
    message: str

    def check(self, item: StrictVariantVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantVarianceRequiredOwnerIdRule:
    message: str

    def check(self, item: StrictVariantVariance) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantVarianceValidator:
    """Runs every rule of a strict variant variance."""

    rules: list[StrictVariantVarianceRule]

    def validate(self, item: StrictVariantVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictVariantVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictVariantVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_variant_variance_validator() -> StrictVariantVarianceValidator:
    return StrictVariantVarianceValidator(
        rules=[StrictVariantVarianceMarginRangeRule(min=6.9, max=282.8), StrictVariantVarianceRequiredCodeRule(message="strict variant variance needs a value"), StrictVariantVarianceCodeLengthRule(max_length=86400), StrictVariantVarianceAllowedOwnerIdRule(allowed=["weighted", "manual", "adaptive"]), StrictVariantVarianceRequiredTitleRule(message="strict variant variance needs an entry"), StrictVariantVarianceRequiredOwnerIdRule(message="strict variant variance needs a value")],
    )


class StrictVariantVarianceStore(Protocol):
    """Keeps strict variant variances by code."""

    def find(self, code: str) -> StrictVariantVariance | None: ...

    def save(self, item: StrictVariantVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictVariantVariance]: ...


@dataclass
class MemoryStrictVariantVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictVariantVariance]
    order: list[str]

    def find(self, code: str) -> StrictVariantVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictVariantVariance) -> None:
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

    def list(self) -> list[StrictVariantVariance]:
        out: list[StrictVariantVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_variant_variance_store() -> StrictVariantVarianceStore:
    return MemoryStrictVariantVarianceStore(items={}, order=[])


@dataclass
class CachedStrictVariantVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictVariantVarianceStore
    entries: dict[str, StrictVariantVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictVariantVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictVariantVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictVariantVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictVariantVariance]:
        return self.inner.list()


def new_cached_strict_variant_variance_store(
    inner: MemoryStrictVariantVarianceStore,
    ttl: int,
    clock: Clock,
) -> StrictVariantVarianceStore:
    return CachedStrictVariantVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictVariantVarianceQuery:
    """Selects strict variant variances. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictVariantVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictVariantVariance]) -> list[StrictVariantVariance]:
        matched: list[StrictVariantVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_variant_variances(
    store: StrictVariantVarianceStore,
    query: StrictVariantVarianceQuery,
) -> list[StrictVariantVariance]:
    return query.apply(store.list())


class StrictVariantVarianceModifier(Protocol):
    """One step of the strict variant variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictVariantVariance, value: float) -> float: ...


@dataclass
class TitleStrictVariantVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictVariantVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStrictVariantVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictVariantVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStrictVariantVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictVariantVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictVariantVarianceEngine:
    """Runs the strict variant variance steps in order and keeps a trace of each."""

    steps: list[StrictVariantVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictVariantVariance) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[StrictVariantVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_variant_variance_engine() -> StrictVariantVarianceEngine:
    return StrictVariantVarianceEngine(
        steps=[TitleStrictVariantVarianceAdjuster(factors={"north": 1.36, "east": 0.85, "south": 0.74}), RoundingStrictVariantVarianceAdjuster(step=5.0), PercentStrictVariantVarianceAdjuster(percent=13.1)],
        trace=[],
        floor=2.4,
        ceiling=15362.1,
    )


@dataclass
class StrictVariantVarianceView:
    """How screens and exports show a strict variant variance."""

    code_text: str
    title: str
    margin: str
    window_days: str
    owner_id: str
    status_label: str


def to_strict_variant_variance_view(item: StrictVariantVariance) -> StrictVariantVarianceView:
    return StrictVariantVarianceView(
        code_text=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        window_days=str(item.window_days),
        owner_id=truncate(item.owner_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_strict_variant_variance_views(items: list[StrictVariantVariance]) -> list[StrictVariantVarianceView]:
    views: list[StrictVariantVarianceView] = []
    for item in items:
        views.append(to_strict_variant_variance_view(item))
    return views


def sum_strict_variant_variance_view(view: StrictVariantVarianceView) -> float:
    parsed_margin = float(view.margin)
    parsed_window_days = int(view.window_days)
    return parsed_margin + float(parsed_window_days)


def merge_strict_variant_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_strict_variant_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-variant-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_variant_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def strict_variant_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_fallback_analysis_thresholds_for_variance(items: list[FallbackAnalysisThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_variant_variances_from_threshold(
    items: list[FallbackAnalysisThreshold],
) -> list[StrictVariantVariance]:
    out: list[StrictVariantVariance] = []
    for item in items:
        derived = new_strict_variant_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_strict_variant_variance(item: StrictVariantVariance) -> str:
    return normalize_fallback_analysis_estimate_code(item.code)
