"""Adaptive evaluation thresholds: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.default_view_request.feature_view_metric import (
    classify_feature_view_metric,
)
from acme_data.domains.mlops.feature_view.default_view_request.pending_feature_view_request import (
    PendingFeatureViewRequest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveEvaluationThresholdStatus(StrEnum):
    """Where a adaptive evaluation threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveEvaluationThreshold:
    """The record of a adaptive evaluation threshold and its current status."""

    code: str
    title: str
    external_ref: str
    column: str
    retries: int
    ends_at: int
    discount: float
    attributes: dict[str, str]
    status: AdaptiveEvaluationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveEvaluationThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveEvaluationThresholdStatus) -> bool:
        match self.status:
            case AdaptiveEvaluationThresholdStatus.DRAFT:
                match next_:
                    case AdaptiveEvaluationThresholdStatus.ACTIVE:
                        return True
                return False
            case AdaptiveEvaluationThresholdStatus.PENDING:
                match next_:
                    case AdaptiveEvaluationThresholdStatus.SUSPENDED | AdaptiveEvaluationThresholdStatus.CLOSED:
                        return True
                return False
            case AdaptiveEvaluationThresholdStatus.ACTIVE:
                match next_:
                    case AdaptiveEvaluationThresholdStatus.SUSPENDED | AdaptiveEvaluationThresholdStatus.CLOSED:
                        return True
                return False
            case AdaptiveEvaluationThresholdStatus.SUSPENDED:
                match next_:
                    case AdaptiveEvaluationThresholdStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveEvaluationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive evaluation threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive evaluation threshold'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(self.discount * float(self.ends_at), 2)

    def copy(self) -> AdaptiveEvaluationThreshold:
        return AdaptiveEvaluationThreshold(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            column=self.column,
            retries=self.retries,
            ends_at=self.ends_at,
            discount=self.discount,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_evaluation_threshold(code: str, title: str) -> AdaptiveEvaluationThreshold:
    """Starts a adaptive evaluation threshold in status draft."""
    return AdaptiveEvaluationThreshold(
        code=code,
        title=title,
        external_ref="",
        column="",
        retries=0,
        ends_at=0,
        discount=0.0,
        attributes={},
        status=AdaptiveEvaluationThresholdStatus.DRAFT,
    )


class AdaptiveEvaluationThresholdRule(Protocol):
    """A rule a adaptive evaluation threshold must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveEvaluationThreshold) -> list[str]: ...


@dataclass
class AdaptiveEvaluationThresholdExternalRefLengthRule:
    max_length: int

    def check(self, item: AdaptiveEvaluationThreshold) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveEvaluationThresholdColumnLengthRule:
    max_length: int

    def check(self, item: AdaptiveEvaluationThreshold) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveEvaluationThresholdAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: AdaptiveEvaluationThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is too long"]
        return []


@dataclass
class AdaptiveEvaluationThresholdValidator:
    """Runs every rule of a adaptive evaluation threshold."""

    rules: list[AdaptiveEvaluationThresholdRule]

    def validate(self, item: AdaptiveEvaluationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveEvaluationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveEvaluationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_evaluation_threshold_validator() -> AdaptiveEvaluationThresholdValidator:
    return AdaptiveEvaluationThresholdValidator(
        rules=[AdaptiveEvaluationThresholdExternalRefLengthRule(max_length=32), AdaptiveEvaluationThresholdColumnLengthRule(max_length=120), AdaptiveEvaluationThresholdAllowedExternalRefRule(allowed=[])],
    )


class AdaptiveEvaluationThresholdStore(Protocol):
    """Keeps adaptive evaluation thresholds by code."""

    def find(self, code: str) -> AdaptiveEvaluationThreshold | None: ...

    def save(self, item: AdaptiveEvaluationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveEvaluationThreshold]: ...


@dataclass
class MemoryAdaptiveEvaluationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveEvaluationThreshold]
    order: list[str]

    def find(self, code: str) -> AdaptiveEvaluationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveEvaluationThreshold) -> None:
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

    def list(self) -> list[AdaptiveEvaluationThreshold]:
        out: list[AdaptiveEvaluationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_evaluation_threshold_store() -> AdaptiveEvaluationThresholdStore:
    return MemoryAdaptiveEvaluationThresholdStore(items={}, order=[])


@dataclass
class CachedAdaptiveEvaluationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveEvaluationThresholdStore
    entries: dict[str, AdaptiveEvaluationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveEvaluationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveEvaluationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveEvaluationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveEvaluationThreshold]:
        return self.inner.list()


def new_cached_adaptive_evaluation_threshold_store(
    inner: MemoryAdaptiveEvaluationThresholdStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveEvaluationThresholdStore:
    return CachedAdaptiveEvaluationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveEvaluationThresholdQuery:
    """Selects adaptive evaluation thresholds. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveEvaluationThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveEvaluationThreshold]) -> list[AdaptiveEvaluationThreshold]:
        matched: list[AdaptiveEvaluationThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_evaluation_thresholds(
    store: AdaptiveEvaluationThresholdStore,
    query: AdaptiveEvaluationThresholdQuery,
) -> list[AdaptiveEvaluationThreshold]:
    return query.apply(store.list())


class AdaptiveEvaluationThresholdFactor(Protocol):
    """One step of the adaptive evaluation threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveEvaluationThreshold, value: float) -> float: ...


@dataclass
class RoundingAdaptiveEvaluationThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveEvaluationThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveEvaluationThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveEvaluationThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveEvaluationThresholdDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: AdaptiveEvaluationThreshold, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class TitleAdaptiveEvaluationThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveEvaluationThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveEvaluationThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveEvaluationThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveEvaluationThresholdEngine:
    """Runs the adaptive evaluation threshold steps in order and keeps a trace of each."""

    steps: list[AdaptiveEvaluationThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveEvaluationThreshold) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveEvaluationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_evaluation_threshold_engine() -> AdaptiveEvaluationThresholdEngine:
    return AdaptiveEvaluationThresholdEngine(
        steps=[RoundingAdaptiveEvaluationThresholdAdjuster(step=0.1), MinimumAdaptiveEvaluationThresholdAdjuster(minimum=23.1), AdaptiveEvaluationThresholdDiscountOffsetAdjuster(weight=1.96), TitleAdaptiveEvaluationThresholdAdjuster(factors={"retail": 1.13, "south": 1.07}), TieredAdaptiveEvaluationThresholdAdjuster(bounds=[1826.0, 4084.0, 8207.0, 9265.0], rates=[0.83, 0.89, 1.08, 1.07])],
        trace=[],
        floor=2.4,
        ceiling=45827.0,
    )


@dataclass
class AdaptiveEvaluationThresholdView:
    """How screens and exports show a adaptive evaluation threshold."""

    code: str
    title_text: str
    external_ref: str
    column: str
    retries_text: str
    ends_at: str
    discount: str
    status_label: str


def to_adaptive_evaluation_threshold_view(item: AdaptiveEvaluationThreshold) -> AdaptiveEvaluationThresholdView:
    return AdaptiveEvaluationThresholdView(
        code=item.code,
        title_text=item.title,
        external_ref=item.external_ref,
        column=item.column,
        retries_text=str(item.retries),
        ends_at=str(item.ends_at),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_evaluation_threshold_views(
    items: list[AdaptiveEvaluationThreshold],
) -> list[AdaptiveEvaluationThresholdView]:
    views: list[AdaptiveEvaluationThresholdView] = []
    for item in items:
        views.append(to_adaptive_evaluation_threshold_view(item))
    return views


def sum_adaptive_evaluation_threshold_view(view: AdaptiveEvaluationThresholdView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_ends_at = int(view.ends_at)
    parsed_discount = float(view.discount)
    return float(parsed_retries) + float(parsed_ends_at) + parsed_discount


@dataclass
class AdaptiveEvaluationThresholdReport:
    """Totals of adaptive evaluation thresholds by title."""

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


def build_adaptive_evaluation_threshold_report(
    title: str,
    items: list[AdaptiveEvaluationThreshold],
    clock: Clock,
) -> AdaptiveEvaluationThresholdReport:
    groups: dict[str, list[AdaptiveEvaluationThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveEvaluationThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return AdaptiveEvaluationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveEvaluationThresholdDesk:
    """Moves adaptive evaluation thresholds through their life cycle and keeps a journal of what it did."""

    store: AdaptiveEvaluationThresholdStore
    validator: AdaptiveEvaluationThresholdValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveEvaluationThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive evaluation threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveEvaluationThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive evaluation threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveEvaluationThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive evaluation threshold {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_adaptive_evaluation_threshold_desk(
    store: AdaptiveEvaluationThresholdStore,
    clock: Clock,
) -> AdaptiveEvaluationThresholdDesk:
    return AdaptiveEvaluationThresholdDesk(
        store=store,
        validator=default_adaptive_evaluation_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_evaluation_threshold_engine(),
    )


def normalize_adaptive_evaluation_threshold_code(code: str) -> str:
    """Puts a adaptive evaluation threshold code in its canonical AET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AET-"):
        return clean
    return f"AET-{clean.replace(' ', '-')}"


def classify_adaptive_evaluation_threshold(score: float) -> str:
    """Names the band a adaptive evaluation threshold score falls in."""
    if score < 62.6:
        return "low"
    if score < 73.2:
        return "high"
    return "minimal"


def merge_adaptive_evaluation_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_evaluation_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-evaluation-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_feature_view_requests_for_threshold(
    items: list[PendingFeatureViewRequest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_adaptive_evaluation_thresholds_from_request(
    items: list[PendingFeatureViewRequest],
) -> list[AdaptiveEvaluationThreshold]:
    out: list[AdaptiveEvaluationThreshold] = []
    for item in items:
        derived = new_adaptive_evaluation_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_adaptive_evaluation_threshold(item: AdaptiveEvaluationThreshold) -> str:
    return classify_feature_view_metric(item.effective_load())
