"""Legacy tag policy variances: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyTagPolicyVarianceStatus(StrEnum):
    """Where a legacy tag policy variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyTagPolicyVariance:
    """A legacy tag policy variance as the tag policy team keeps it."""

    code: str
    label: str
    margin: float
    updated_at: int
    name: str
    ratio: float
    attributes: dict[str, str]
    summary: str
    created_at: int
    status: LegacyTagPolicyVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTagPolicyVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyTagPolicyVarianceStatus) -> bool:
        match self.status:
            case LegacyTagPolicyVarianceStatus.OPEN:
                return next_ == LegacyTagPolicyVarianceStatus.ARCHIVED
            case LegacyTagPolicyVarianceStatus.IN_REVIEW:
                match next_:
                    case LegacyTagPolicyVarianceStatus.RESOLVED | LegacyTagPolicyVarianceStatus.REOPENED:
                        return True
                return False
            case LegacyTagPolicyVarianceStatus.RESOLVED:
                return next_ == LegacyTagPolicyVarianceStatus.REOPENED or next_ == LegacyTagPolicyVarianceStatus.ARCHIVED
            case LegacyTagPolicyVarianceStatus.REOPENED:
                match next_:
                    case LegacyTagPolicyVarianceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTagPolicyVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy tag policy variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) - self.margin, 2)

    def copy(self) -> LegacyTagPolicyVariance:
        return LegacyTagPolicyVariance(
            code=self.code,
            label=self.label,
            margin=self.margin,
            updated_at=self.updated_at,
            name=self.name,
            ratio=self.ratio,
            attributes=self.attributes,
            summary=self.summary,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_tag_policy_variance(code: str, label: str) -> LegacyTagPolicyVariance:
    """Starts a legacy tag policy variance in status open."""
    return LegacyTagPolicyVariance(
        code=code,
        label=label,
        margin=0.0,
        updated_at=0,
        name="",
        ratio=0.0,
        attributes={},
        summary="",
        created_at=0,
        status=LegacyTagPolicyVarianceStatus.OPEN,
    )


class LegacyTagPolicyVarianceRule(Protocol):
    """A rule a legacy tag policy variance must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTagPolicyVariance) -> list[str]: ...


@dataclass
class LegacyTagPolicyVarianceRequiredLabelRule:
    message: str

    def check(self, item: LegacyTagPolicyVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyVarianceUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyTagPolicyVariance) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTagPolicyVarianceMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTagPolicyVariance) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class LegacyTagPolicyVarianceSummaryLengthRule:
    max_length: int

    def check(self, item: LegacyTagPolicyVariance) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTagPolicyVarianceValidator:
    """Runs every rule of a legacy tag policy variance."""

    rules: list[LegacyTagPolicyVarianceRule]

    def validate(self, item: LegacyTagPolicyVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyTagPolicyVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTagPolicyVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_tag_policy_variance_validator() -> LegacyTagPolicyVarianceValidator:
    return LegacyTagPolicyVarianceValidator(
        rules=[LegacyTagPolicyVarianceRequiredLabelRule(message="legacy tag policy variance needs a value"), LegacyTagPolicyVarianceUpdatedAtRangeRule(min=64, max=3600), LegacyTagPolicyVarianceMarginRangeRule(min=0.3, max=746.9), LegacyTagPolicyVarianceSummaryLengthRule(max_length=255)],
    )


class LegacyTagPolicyVarianceStore(Protocol):
    """Keeps legacy tag policy variances by code."""

    def find(self, code: str) -> LegacyTagPolicyVariance | None: ...

    def save(self, item: LegacyTagPolicyVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTagPolicyVariance]: ...


@dataclass
class MemoryLegacyTagPolicyVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTagPolicyVariance]
    order: list[str]

    def find(self, code: str) -> LegacyTagPolicyVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTagPolicyVariance) -> None:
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

    def list(self) -> list[LegacyTagPolicyVariance]:
        out: list[LegacyTagPolicyVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_tag_policy_variance_store() -> LegacyTagPolicyVarianceStore:
    return MemoryLegacyTagPolicyVarianceStore(items={}, order=[])


@dataclass
class CachedLegacyTagPolicyVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTagPolicyVarianceStore
    entries: dict[str, LegacyTagPolicyVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTagPolicyVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTagPolicyVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTagPolicyVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTagPolicyVariance]:
        return self.inner.list()


def new_cached_legacy_tag_policy_variance_store(
    inner: MemoryLegacyTagPolicyVarianceStore,
    ttl: int,
    clock: Clock,
) -> LegacyTagPolicyVarianceStore:
    return CachedLegacyTagPolicyVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTagPolicyVarianceQuery:
    """Selects legacy tag policy variances. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTagPolicyVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTagPolicyVariance]) -> list[LegacyTagPolicyVariance]:
        matched: list[LegacyTagPolicyVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_tag_policy_variances(
    store: LegacyTagPolicyVarianceStore,
    query: LegacyTagPolicyVarianceQuery,
) -> list[LegacyTagPolicyVariance]:
    return query.apply(store.list())


class LegacyTagPolicyVarianceStep(Protocol):
    """One step of the legacy tag policy variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTagPolicyVariance, value: float) -> float: ...


@dataclass
class LegacyTagPolicyVarianceRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: LegacyTagPolicyVariance, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class LabelLegacyTagPolicyVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyTagPolicyVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLegacyTagPolicyVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyTagPolicyVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyTagPolicyVarianceEngine:
    """Runs the legacy tag policy variance steps in order and keeps a trace of each."""

    steps: list[LegacyTagPolicyVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyTagPolicyVariance) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyTagPolicyVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_tag_policy_variance_engine() -> LegacyTagPolicyVarianceEngine:
    return LegacyTagPolicyVarianceEngine(
        steps=[LegacyTagPolicyVarianceRatioOffsetAdjuster(weight=1.1), LabelLegacyTagPolicyVarianceAdjuster(factors={"central": 0.99, "east": 0.9, "west": 1.15}), PercentLegacyTagPolicyVarianceAdjuster(percent=22.2)],
        trace=[],
        floor=0.5,
        ceiling=88297.0,
    )


@dataclass
class LegacyTagPolicyVarianceView:
    """How screens and exports show a legacy tag policy variance."""

    code: str
    label: str
    margin: str
    updated_at_text: str
    name: str
    ratio_text: str
    summary: str
    created_at: str
    status_label: str


def to_legacy_tag_policy_variance_view(item: LegacyTagPolicyVariance) -> LegacyTagPolicyVarianceView:
    return LegacyTagPolicyVarianceView(
        code=item.code,
        label=truncate(item.label, 120),
        margin=format(item.margin, ".2f"),
        updated_at_text=str(item.updated_at),
        name=item.name,
        ratio_text=format(item.ratio, ".2f"),
        summary=truncate(item.summary, 80),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_tag_policy_variance_views(items: list[LegacyTagPolicyVariance]) -> list[LegacyTagPolicyVarianceView]:
    views: list[LegacyTagPolicyVarianceView] = []
    for item in items:
        views.append(to_legacy_tag_policy_variance_view(item))
    return views


def sum_legacy_tag_policy_variance_view(view: LegacyTagPolicyVarianceView) -> float:
    parsed_margin = float(view.margin)
    parsed_updated_at = int(view.updated_at_text)
    parsed_ratio = float(view.ratio_text)
    return parsed_margin + float(parsed_updated_at) + parsed_ratio


@dataclass
class LegacyTagPolicyVarianceReport:
    """Totals of legacy tag policy variances by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_tag_policy_variance_report(
    title: str,
    items: list[LegacyTagPolicyVariance],
    clock: Clock,
) -> LegacyTagPolicyVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyTagPolicyVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyTagPolicyVarianceWorkflow:
    """Moves legacy tag policy variances through their life cycle and keeps a journal of what it did."""

    store: LegacyTagPolicyVarianceStore
    validator: LegacyTagPolicyVarianceValidator
    clock: Clock
    journal: list[str]
    engine: LegacyTagPolicyVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTagPolicyVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTagPolicyVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy variance {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_legacy_tag_policy_variance_workflow(
    store: LegacyTagPolicyVarianceStore,
    clock: Clock,
) -> LegacyTagPolicyVarianceWorkflow:
    return LegacyTagPolicyVarianceWorkflow(
        store=store,
        validator=default_legacy_tag_policy_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_tag_policy_variance_engine(),
    )


def merge_legacy_tag_policy_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_tag_policy_variance(score: float) -> str:
    """Names the band a legacy tag policy variance score falls in."""
    if score < 27.8:
        return "watch"
    if score < 73.6:
        return "minimal"
    if score < 81.6:
        return "elevated"
    return "low"


def normalize_legacy_tag_policy_variance_code(code: str) -> str:
    """Puts a legacy tag policy variance code in its canonical LTPV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTPV-"):
        return clean
    return f"LTPV-{clean.replace(' ', '-')}"
