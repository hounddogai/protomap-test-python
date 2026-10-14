"""Weighted experiment tiers: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.digest.legacy_guardrail_audit import LegacyGuardrailAudit
from acme_data.domains.experimentation.guardrail.digest.primary_guardrail_template import (
    primary_guardrail_template_bucket,
)
from acme_data.domains.experimentation.metric.digest.capped_metric_entry import CappedMetricEntry
from acme_data.domains.experimentation.metric.digest.metric_request import metric_request_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedExperimentTierStatus(StrEnum):
    """Where a weighted experiment tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedExperimentTier:
    """A weighted experiment tier as the experiment team keeps it."""

    code: str
    label: str
    visible: bool
    source: str
    segment: str
    column: str
    quantity: int
    owner_id: str
    external_ref: str
    threshold: float
    score: float
    status: WeightedExperimentTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExperimentTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedExperimentTierStatus) -> bool:
        match self.status:
            case WeightedExperimentTierStatus.OPEN:
                return next_ == WeightedExperimentTierStatus.RESOLVED or next_ == WeightedExperimentTierStatus.ARCHIVED
            case WeightedExperimentTierStatus.IN_REVIEW:
                return next_ == WeightedExperimentTierStatus.REOPENED
            case WeightedExperimentTierStatus.RESOLVED:
                return next_ == WeightedExperimentTierStatus.REOPENED
            case WeightedExperimentTierStatus.REOPENED:
                return next_ == WeightedExperimentTierStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedExperimentTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted experiment tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(self.score + float(self.quantity), 2)

    def copy(self) -> WeightedExperimentTier:
        return WeightedExperimentTier(
            code=self.code,
            label=self.label,
            visible=self.visible,
            source=self.source,
            segment=self.segment,
            column=self.column,
            quantity=self.quantity,
            owner_id=self.owner_id,
            external_ref=self.external_ref,
            threshold=self.threshold,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_experiment_tier(code: str, label: str) -> WeightedExperimentTier:
    """Starts a weighted experiment tier in status open."""
    return WeightedExperimentTier(
        code=code,
        label=label,
        visible=False,
        source="",
        segment="",
        column="",
        quantity=0,
        owner_id="",
        external_ref="",
        threshold=0.0,
        score=0.0,
        status=WeightedExperimentTierStatus.OPEN,
    )


class WeightedExperimentTierRule(Protocol):
    """A rule a weighted experiment tier must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExperimentTier) -> list[str]: ...


@dataclass
class WeightedExperimentTierLabelLengthRule:
    max_length: int

    def check(self, item: WeightedExperimentTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExperimentTierRequiredCodeRule:
    message: str

    def check(self, item: WeightedExperimentTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExperimentTierSourceLengthRule:
    max_length: int

    def check(self, item: WeightedExperimentTier) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExperimentTierValidator:
    """Runs every rule of a weighted experiment tier."""

    rules: list[WeightedExperimentTierRule]

    def validate(self, item: WeightedExperimentTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedExperimentTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExperimentTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_experiment_tier_validator() -> WeightedExperimentTierValidator:
    return WeightedExperimentTierValidator(
        rules=[WeightedExperimentTierLabelLengthRule(max_length=120), WeightedExperimentTierRequiredCodeRule(message="weighted experiment tier needs a value"), WeightedExperimentTierSourceLengthRule(max_length=120)],
    )


class WeightedExperimentTierStore(Protocol):
    """Keeps weighted experiment tiers by code."""

    def find(self, code: str) -> WeightedExperimentTier | None: ...

    def save(self, item: WeightedExperimentTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExperimentTier]: ...


@dataclass
class MemoryWeightedExperimentTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExperimentTier]
    order: list[str]

    def find(self, code: str) -> WeightedExperimentTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExperimentTier) -> None:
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

    def list(self) -> list[WeightedExperimentTier]:
        out: list[WeightedExperimentTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_experiment_tier_store() -> WeightedExperimentTierStore:
    return MemoryWeightedExperimentTierStore(items={}, order=[])


@dataclass
class CachedWeightedExperimentTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExperimentTierStore
    entries: dict[str, WeightedExperimentTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExperimentTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExperimentTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExperimentTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExperimentTier]:
        return self.inner.list()


def new_cached_weighted_experiment_tier_store(
    inner: MemoryWeightedExperimentTierStore,
    ttl: int,
    clock: Clock,
) -> WeightedExperimentTierStore:
    return CachedWeightedExperimentTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExperimentTierQuery:
    """Selects weighted experiment tiers. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExperimentTier) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExperimentTier]) -> list[WeightedExperimentTier]:
        matched: list[WeightedExperimentTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_experiment_tiers(
    store: WeightedExperimentTierStore,
    query: WeightedExperimentTierQuery,
) -> list[WeightedExperimentTier]:
    return query.apply(store.list())


class WeightedExperimentTierAdjuster(Protocol):
    """One step of the weighted experiment tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExperimentTier, value: float) -> float: ...


@dataclass
class TieredWeightedExperimentTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedExperimentTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedExperimentTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExperimentTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedExperimentTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExperimentTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWeightedExperimentTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExperimentTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedExperimentTierEngine:
    """Runs the weighted experiment tier steps in order and keeps a trace of each."""

    steps: list[WeightedExperimentTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedExperimentTier) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[WeightedExperimentTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_experiment_tier_engine(flags: Registry) -> WeightedExperimentTierEngine:
    return WeightedExperimentTierEngine(
        steps=[TieredWeightedExperimentTierAdjuster(bounds=[6264.0, 9967.0], rates=[1.04, 1.17]), FlaggedWeightedExperimentTierAdjuster(flags=flags, flag="weighted-experiment-tier-legacy", percent=9.2), MinimumWeightedExperimentTierAdjuster(minimum=41.8), CapWeightedExperimentTierAdjuster(cap=11509.0)],
        trace=[],
        floor=1.5,
        ceiling=77149.1,
    )


@dataclass
class WeightedExperimentTierView:
    """How screens and exports show a weighted experiment tier."""

    code: str
    label: str
    visible: str
    source_text: str
    segment: str
    column_text: str
    quantity: str
    owner_id: str
    external_ref: str
    threshold: str
    score_text: str
    status_label: str


def to_weighted_experiment_tier_view(item: WeightedExperimentTier) -> WeightedExperimentTierView:
    return WeightedExperimentTierView(
        code=truncate(item.code, 120),
        label=item.label,
        visible=f"{item.visible}",
        source_text=item.source,
        segment=item.segment,
        column_text=item.column,
        quantity=str(item.quantity),
        owner_id=item.owner_id,
        external_ref=truncate(item.external_ref, 80),
        threshold=format(item.threshold, ".2f"),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_experiment_tier_views(items: list[WeightedExperimentTier]) -> list[WeightedExperimentTierView]:
    views: list[WeightedExperimentTierView] = []
    for item in items:
        views.append(to_weighted_experiment_tier_view(item))
    return views


def sum_weighted_experiment_tier_view(view: WeightedExperimentTierView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_threshold = float(view.threshold)
    parsed_score = float(view.score_text)
    return float(parsed_quantity) + parsed_threshold + parsed_score


@dataclass
class WeightedExperimentTierReport:
    """Totals of weighted experiment tiers by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_weighted_experiment_tier_report(
    title: str,
    items: list[WeightedExperimentTier],
    clock: Clock,
) -> WeightedExperimentTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedExperimentTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedExperimentTierManager:
    """Moves weighted experiment tiers through their life cycle and keeps a journal of what it did."""

    store: WeightedExperimentTierStore
    validator: WeightedExperimentTierValidator
    clock: Clock
    journal: list[str]
    engine: WeightedExperimentTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted experiment tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedExperimentTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted experiment tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedExperimentTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted experiment tier {code} not found")
        result = self.engine.price(item)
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


def new_weighted_experiment_tier_manager(
    store: WeightedExperimentTierStore,
    clock: Clock,
    flags: Registry,
) -> WeightedExperimentTierManager:
    return WeightedExperimentTierManager(
        store=store,
        validator=default_weighted_experiment_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_experiment_tier_engine(flags),
    )


def probe_weighted_experiment_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-experiment-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_experiment_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_weighted_experiment_tier_code(code: str) -> str:
    """Puts a weighted experiment tier code in its canonical WET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WET-"):
        return clean
    return f"WET-{clean.replace(' ', '-')}"


def classify_weighted_experiment_tier(score: float) -> str:
    """Names the band a weighted experiment tier score falls in."""
    if score < 25.8:
        return "low"
    if score < 38.9:
        return "ok"
    if score < 46.8:
        return "high"
    if score < 78.0:
        return "elevated"
    return "medium"


def summarize_capped_metric_entries_for_tier(items: list[CappedMetricEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_experiment_tiers_from_entry(items: list[CappedMetricEntry]) -> list[WeightedExperimentTier]:
    out: list[WeightedExperimentTier] = []
    for item in items:
        derived = new_weighted_experiment_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_weighted_experiment_tier(item: WeightedExperimentTier) -> str:
    return metric_request_bucket(item.net_value())


def summarize_legacy_guardrail_audits_for_tier(items: list[LegacyGuardrailAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_weighted_experiment_tiers_from_audit(items: list[LegacyGuardrailAudit]) -> list[WeightedExperimentTier]:
    out: list[WeightedExperimentTier] = []
    for item in items:
        derived = new_weighted_experiment_tier(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_weighted_experiment_tier_extra(item: WeightedExperimentTier) -> str:
    return primary_guardrail_template_bucket(item.net_value())
