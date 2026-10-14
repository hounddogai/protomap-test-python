"""Weighted audit reviews: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.rule_schedule.scheduled_masking_rule_schedule import (
    scheduled_masking_rule_schedule_bucket,
)
from acme_data.domains.governance.masking_rule.rule_schedule.tiered_masking_rule_score import TieredMaskingRuleScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedAuditReviewStatus(StrEnum):
    """Where a weighted audit review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedAuditReview:
    """One weighted audit review, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    locale: str
    revision: int
    status: WeightedAuditReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAuditReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedAuditReviewStatus) -> bool:
        match self.status:
            case WeightedAuditReviewStatus.NEW:
                match next_:
                    case WeightedAuditReviewStatus.RUNNING:
                        return True
                return False
            case WeightedAuditReviewStatus.QUEUED:
                match next_:
                    case WeightedAuditReviewStatus.RUNNING:
                        return True
                return False
            case WeightedAuditReviewStatus.RUNNING:
                return next_ == WeightedAuditReviewStatus.FAILED
            case WeightedAuditReviewStatus.DONE:
                return next_ == WeightedAuditReviewStatus.FAILED
        return False

    def move_to(self, next_: WeightedAuditReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted audit review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> WeightedAuditReview:
        return WeightedAuditReview(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            locale=self.locale,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_audit_review(code: str, label: str) -> WeightedAuditReview:
    """Starts a weighted audit review in status new."""
    return WeightedAuditReview(
        code=code,
        label=label,
        job_id="",
        locale="",
        revision=0,
        status=WeightedAuditReviewStatus.NEW,
    )


class WeightedAuditReviewRule(Protocol):
    """A rule a weighted audit review must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAuditReview) -> list[str]: ...


@dataclass
class WeightedAuditReviewLocaleLengthRule:
    max_length: int

    def check(self, item: WeightedAuditReview) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAuditReviewAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: WeightedAuditReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is not allowed"]
        return []


@dataclass
class WeightedAuditReviewRequiredCodeRule:
    message: str

    def check(self, item: WeightedAuditReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAuditReviewValidator:
    """Runs every rule of a weighted audit review."""

    rules: list[WeightedAuditReviewRule]

    def validate(self, item: WeightedAuditReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedAuditReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAuditReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_audit_review_validator() -> WeightedAuditReviewValidator:
    return WeightedAuditReviewValidator(
        rules=[WeightedAuditReviewLocaleLengthRule(max_length=32), WeightedAuditReviewAllowedJobIdRule(allowed=["lenient", "regional", "tiered"]), WeightedAuditReviewRequiredCodeRule(message="weighted audit review needs this field")],
    )


class WeightedAuditReviewStore(Protocol):
    """Keeps weighted audit reviews by code."""

    def find(self, code: str) -> WeightedAuditReview | None: ...

    def save(self, item: WeightedAuditReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAuditReview]: ...


@dataclass
class MemoryWeightedAuditReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAuditReview]
    order: list[str]

    def find(self, code: str) -> WeightedAuditReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAuditReview) -> None:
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

    def list(self) -> list[WeightedAuditReview]:
        out: list[WeightedAuditReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_audit_review_store() -> WeightedAuditReviewStore:
    return MemoryWeightedAuditReviewStore(items={}, order=[])


@dataclass
class CachedWeightedAuditReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAuditReviewStore
    entries: dict[str, WeightedAuditReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAuditReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAuditReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAuditReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAuditReview]:
        return self.inner.list()


def new_cached_weighted_audit_review_store(
    inner: MemoryWeightedAuditReviewStore,
    ttl: int,
    clock: Clock,
) -> WeightedAuditReviewStore:
    return CachedWeightedAuditReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAuditReviewQuery:
    """Selects weighted audit reviews. Empty fields match all."""

    locale: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAuditReview) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAuditReview]) -> list[WeightedAuditReview]:
        matched: list[WeightedAuditReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_audit_reviews(
    store: WeightedAuditReviewStore,
    query: WeightedAuditReviewQuery,
) -> list[WeightedAuditReview]:
    return query.apply(store.list())


class WeightedAuditReviewModifier(Protocol):
    """One step of the weighted audit review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAuditReview, value: float) -> float: ...


@dataclass
class RoundingWeightedAuditReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedAuditReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedAuditReviewRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: WeightedAuditReview, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class LocaleWeightedAuditReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: WeightedAuditReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedAuditReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedAuditReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedAuditReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedAuditReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedAuditReviewEngine:
    """Runs the weighted audit review steps in order and keeps a trace of each."""

    steps: list[WeightedAuditReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedAuditReview) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WeightedAuditReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_audit_review_engine() -> WeightedAuditReviewEngine:
    return WeightedAuditReviewEngine(
        steps=[RoundingWeightedAuditReviewAdjuster(step=0.5), WeightedAuditReviewRevisionOffsetAdjuster(weight=1.15), LocaleWeightedAuditReviewAdjuster(factors={"online": 0.75, "retail": 1.04, "west": 1.26}), PercentWeightedAuditReviewAdjuster(percent=-23.4), CapWeightedAuditReviewAdjuster(cap=24543.0)],
        trace=[],
        floor=0.4,
        ceiling=16957.9,
    )


@dataclass
class WeightedAuditReviewView:
    """How screens and exports show a weighted audit review."""

    code: str
    label: str
    job_id_text: str
    locale_text: str
    revision: str
    status_label: str


def to_weighted_audit_review_view(item: WeightedAuditReview) -> WeightedAuditReviewView:
    return WeightedAuditReviewView(
        code=item.code,
        label=item.label,
        job_id_text=truncate(item.job_id, 40),
        locale_text=truncate(item.locale, 120),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_audit_review_views(items: list[WeightedAuditReview]) -> list[WeightedAuditReviewView]:
    views: list[WeightedAuditReviewView] = []
    for item in items:
        views.append(to_weighted_audit_review_view(item))
    return views


def sum_weighted_audit_review_view(view: WeightedAuditReviewView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class WeightedAuditReviewReport:
    """Totals of weighted audit reviews by locale."""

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


def build_weighted_audit_review_report(
    title: str,
    items: list[WeightedAuditReview],
    clock: Clock,
) -> WeightedAuditReviewReport:
    groups: dict[str, list[WeightedAuditReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedAuditReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return WeightedAuditReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedAuditReviewCoordinator:
    """Moves weighted audit reviews through their life cycle and keeps a journal of what it did."""

    store: WeightedAuditReviewStore
    validator: WeightedAuditReviewValidator
    clock: Clock
    journal: list[str]
    engine: WeightedAuditReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit review {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedAuditReviewStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedAuditReviewStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit review {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_weighted_audit_review_coordinator(
    store: WeightedAuditReviewStore,
    clock: Clock,
) -> WeightedAuditReviewCoordinator:
    return WeightedAuditReviewCoordinator(
        store=store,
        validator=default_weighted_audit_review_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_audit_review_engine(),
    )


def weighted_audit_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_audit_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_audit_review(score: float) -> str:
    """Names the band a weighted audit review score falls in."""
    if score < 13.7:
        return "critical"
    if score < 34.5:
        return "low"
    if score < 45.9:
        return "minimal"
    return "high"


def summarize_tiered_masking_rule_scores_for_review(items: list[TieredMaskingRuleScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_weighted_audit_reviews_from_score(items: list[TieredMaskingRuleScore]) -> list[WeightedAuditReview]:
    out: list[WeightedAuditReview] = []
    for item in items:
        derived = new_weighted_audit_review(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_weighted_audit_review(item: WeightedAuditReview) -> str:
    return scheduled_masking_rule_schedule_bucket(item.measured_value())
