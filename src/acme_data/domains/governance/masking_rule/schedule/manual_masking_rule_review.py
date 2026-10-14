"""Manual masking rule reviews: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_group.manual_access_request_summary import (
    ManualAccessRequestSummary,
)
from acme_data.domains.governance.access_request.request_group.primary_access_request_ledger import (
    primary_access_request_ledger_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualMaskingRuleReviewStatus(StrEnum):
    """Where a manual masking rule review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualMaskingRuleReview:
    """The record of a manual masking rule review and its current status."""

    code: str
    label: str
    segment: str
    locale: str
    country: str
    quantity: int
    source: str
    ends_at: int
    maximum: float
    status: ManualMaskingRuleReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMaskingRuleReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualMaskingRuleReviewStatus) -> bool:
        match self.status:
            case ManualMaskingRuleReviewStatus.REQUESTED:
                return next_ == ManualMaskingRuleReviewStatus.REVOKED
            case ManualMaskingRuleReviewStatus.GRANTED:
                return next_ == ManualMaskingRuleReviewStatus.REVOKED or next_ == ManualMaskingRuleReviewStatus.EXPIRED
            case ManualMaskingRuleReviewStatus.REVOKED:
                return next_ == ManualMaskingRuleReviewStatus.EXPIRED
        return False

    def move_to(self, next_: ManualMaskingRuleReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual masking rule review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'manual masking rule review'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.ends_at) + self.maximum, 2)

    def copy(self) -> ManualMaskingRuleReview:
        return ManualMaskingRuleReview(
            code=self.code,
            label=self.label,
            segment=self.segment,
            locale=self.locale,
            country=self.country,
            quantity=self.quantity,
            source=self.source,
            ends_at=self.ends_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_masking_rule_review(code: str, label: str) -> ManualMaskingRuleReview:
    """Starts a manual masking rule review in status requested."""
    return ManualMaskingRuleReview(
        code=code,
        label=label,
        segment="",
        locale="",
        country="",
        quantity=0,
        source="",
        ends_at=0,
        maximum=0.0,
        status=ManualMaskingRuleReviewStatus.REQUESTED,
    )


class ManualMaskingRuleReviewRule(Protocol):
    """A rule a manual masking rule review must pass. Check returns its problems, or none."""

    def check(self, item: ManualMaskingRuleReview) -> list[str]: ...


@dataclass
class ManualMaskingRuleReviewRequiredCodeRule:
    message: str

    def check(self, item: ManualMaskingRuleReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMaskingRuleReviewAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: ManualMaskingRuleReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is unknown"]
        return []


@dataclass
class ManualMaskingRuleReviewRequiredLabelRule:
    message: str

    def check(self, item: ManualMaskingRuleReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMaskingRuleReviewLabelLengthRule:
    max_length: int

    def check(self, item: ManualMaskingRuleReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMaskingRuleReviewCodeLengthRule:
    max_length: int

    def check(self, item: ManualMaskingRuleReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMaskingRuleReviewValidator:
    """Runs every rule of a manual masking rule review."""

    rules: list[ManualMaskingRuleReviewRule]

    def validate(self, item: ManualMaskingRuleReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualMaskingRuleReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMaskingRuleReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_masking_rule_review_validator() -> ManualMaskingRuleReviewValidator:
    return ManualMaskingRuleReviewValidator(
        rules=[ManualMaskingRuleReviewRequiredCodeRule(message="manual masking rule review needs a value"), ManualMaskingRuleReviewAllowedSegmentRule(allowed=[]), ManualMaskingRuleReviewRequiredLabelRule(message="manual masking rule review needs an entry"), ManualMaskingRuleReviewLabelLengthRule(max_length=16), ManualMaskingRuleReviewCodeLengthRule(max_length=64)],
    )


class ManualMaskingRuleReviewStore(Protocol):
    """Keeps manual masking rule reviews by code."""

    def find(self, code: str) -> ManualMaskingRuleReview | None: ...

    def save(self, item: ManualMaskingRuleReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMaskingRuleReview]: ...


@dataclass
class MemoryManualMaskingRuleReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMaskingRuleReview]
    order: list[str]

    def find(self, code: str) -> ManualMaskingRuleReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMaskingRuleReview) -> None:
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

    def list(self) -> list[ManualMaskingRuleReview]:
        out: list[ManualMaskingRuleReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_masking_rule_review_store() -> ManualMaskingRuleReviewStore:
    return MemoryManualMaskingRuleReviewStore(items={}, order=[])


@dataclass
class CachedManualMaskingRuleReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMaskingRuleReviewStore
    entries: dict[str, ManualMaskingRuleReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMaskingRuleReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMaskingRuleReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMaskingRuleReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMaskingRuleReview]:
        return self.inner.list()


def new_cached_manual_masking_rule_review_store(
    inner: MemoryManualMaskingRuleReviewStore,
    ttl: int,
    clock: Clock,
) -> ManualMaskingRuleReviewStore:
    return CachedManualMaskingRuleReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMaskingRuleReviewQuery:
    """Selects manual masking rule reviews. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMaskingRuleReview) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMaskingRuleReview]) -> list[ManualMaskingRuleReview]:
        matched: list[ManualMaskingRuleReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_masking_rule_reviews(
    store: ManualMaskingRuleReviewStore,
    query: ManualMaskingRuleReviewQuery,
) -> list[ManualMaskingRuleReview]:
    return query.apply(store.list())


class ManualMaskingRuleReviewStep(Protocol):
    """One step of the manual masking rule review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualMaskingRuleReview, value: float) -> float: ...


@dataclass
class RoundingManualMaskingRuleReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualMaskingRuleReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualMaskingRuleReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualMaskingRuleReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualMaskingRuleReviewEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ManualMaskingRuleReview, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapManualMaskingRuleReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualMaskingRuleReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualMaskingRuleReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualMaskingRuleReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualMaskingRuleReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualMaskingRuleReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualMaskingRuleReviewEngine:
    """Runs the manual masking rule review steps in order and keeps a trace of each."""

    steps: list[ManualMaskingRuleReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualMaskingRuleReview) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[ManualMaskingRuleReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_masking_rule_review_engine() -> ManualMaskingRuleReviewEngine:
    return ManualMaskingRuleReviewEngine(
        steps=[RoundingManualMaskingRuleReviewAdjuster(step=0.5), PercentManualMaskingRuleReviewAdjuster(percent=5.3), ManualMaskingRuleReviewEndsAtOffsetAdjuster(weight=0.83), CapManualMaskingRuleReviewAdjuster(cap=28629.0), MinimumManualMaskingRuleReviewAdjuster(minimum=47.5), TieredManualMaskingRuleReviewAdjuster(bounds=[1184.0, 1380.0, 4679.0, 4689.0], rates=[0.9, 0.97, 0.91, 0.88])],
        trace=[],
        floor=2.8,
        ceiling=81496.7,
    )


@dataclass
class ManualMaskingRuleReviewView:
    """How screens and exports show a manual masking rule review."""

    code: str
    label: str
    segment: str
    locale: str
    country: str
    quantity_text: str
    source: str
    ends_at: str
    maximum: str
    status_label: str


def to_manual_masking_rule_review_view(item: ManualMaskingRuleReview) -> ManualMaskingRuleReviewView:
    return ManualMaskingRuleReviewView(
        code=item.code,
        label=item.label,
        segment=truncate(item.segment, 80),
        locale=item.locale,
        country=item.country,
        quantity_text=str(item.quantity),
        source=item.source,
        ends_at=str(item.ends_at),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_masking_rule_review_views(items: list[ManualMaskingRuleReview]) -> list[ManualMaskingRuleReviewView]:
    views: list[ManualMaskingRuleReviewView] = []
    for item in items:
        views.append(to_manual_masking_rule_review_view(item))
    return views


def sum_manual_masking_rule_review_view(view: ManualMaskingRuleReviewView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_ends_at = int(view.ends_at)
    parsed_maximum = float(view.maximum)
    return float(parsed_quantity) + float(parsed_ends_at) + parsed_maximum


@dataclass
class ManualMaskingRuleReviewReport:
    """Totals of manual masking rule reviews by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_manual_masking_rule_review_report(
    title: str,
    items: list[ManualMaskingRuleReview],
    clock: Clock,
) -> ManualMaskingRuleReviewReport:
    groups: dict[str, list[ManualMaskingRuleReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualMaskingRuleReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ManualMaskingRuleReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualMaskingRuleReviewService:
    """Moves manual masking rule reviews through their life cycle and keeps a journal of what it did."""

    store: ManualMaskingRuleReviewStore
    validator: ManualMaskingRuleReviewValidator
    clock: Clock
    journal: list[str]
    engine: ManualMaskingRuleReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual masking rule review {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualMaskingRuleReviewStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual masking rule review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualMaskingRuleReviewStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual masking rule review {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_masking_rule_review_service(
    store: ManualMaskingRuleReviewStore,
    clock: Clock,
) -> ManualMaskingRuleReviewService:
    return ManualMaskingRuleReviewService(
        store=store,
        validator=default_manual_masking_rule_review_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_masking_rule_review_engine(),
    )


def probe_manual_masking_rule_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-masking-rule-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_masking_rule_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_masking_rule_review_code(code: str) -> str:
    """Puts a manual masking rule review code in its canonical MMRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MMRR-"):
        return clean
    return f"MMRR-{clean.replace(' ', '-')}"


def manual_masking_rule_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_manual_access_request_summaries_for_review(
    items: list[ManualAccessRequestSummary],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_manual_masking_rule_reviews_from_summary(
    items: list[ManualAccessRequestSummary],
) -> list[ManualMaskingRuleReview]:
    out: list[ManualMaskingRuleReview] = []
    for item in items:
        derived = new_manual_masking_rule_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_manual_masking_rule_review(item: ManualMaskingRuleReview) -> float:
    return primary_access_request_ledger_weight(3, True)
