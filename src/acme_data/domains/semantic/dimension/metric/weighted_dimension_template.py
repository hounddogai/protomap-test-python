"""Weighted dimension templates: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.estimate.dimension_segment import DimensionSegment
from acme_data.domains.semantic.dimension.estimate.weighted_dimension_plan import classify_weighted_dimension_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedDimensionTemplateStatus(StrEnum):
    """Where a weighted dimension template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedDimensionTemplate:
    """A weighted dimension template. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    retries: int
    source: str
    feature_name: str
    grace_days: int
    category: str
    status: WeightedDimensionTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDimensionTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedDimensionTemplateStatus) -> bool:
        match self.status:
            case WeightedDimensionTemplateStatus.OPEN:
                return next_ == WeightedDimensionTemplateStatus.RESOLVED or next_ == WeightedDimensionTemplateStatus.REOPENED
            case WeightedDimensionTemplateStatus.IN_REVIEW:
                return next_ == WeightedDimensionTemplateStatus.RESOLVED or next_ == WeightedDimensionTemplateStatus.REOPENED
            case WeightedDimensionTemplateStatus.RESOLVED:
                return next_ == WeightedDimensionTemplateStatus.REOPENED or next_ == WeightedDimensionTemplateStatus.ARCHIVED
            case WeightedDimensionTemplateStatus.REOPENED:
                match next_:
                    case WeightedDimensionTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDimensionTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dimension template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) - float(self.retries), 2)

    def copy(self) -> WeightedDimensionTemplate:
        return WeightedDimensionTemplate(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            retries=self.retries,
            source=self.source,
            feature_name=self.feature_name,
            grace_days=self.grace_days,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_dimension_template(code: str, title: str) -> WeightedDimensionTemplate:
    """Starts a weighted dimension template in status open."""
    return WeightedDimensionTemplate(
        code=code,
        title=title,
        expires_at=0,
        retries=0,
        source="",
        feature_name="",
        grace_days=0,
        category="",
        status=WeightedDimensionTemplateStatus.OPEN,
    )


class WeightedDimensionTemplateRule(Protocol):
    """A rule a weighted dimension template must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDimensionTemplate) -> list[str]: ...


@dataclass
class WeightedDimensionTemplateGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDimensionTemplate) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class WeightedDimensionTemplateRequiredTitleRule:
    message: str

    def check(self, item: WeightedDimensionTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDimensionTemplateFeatureNameLengthRule:
    max_length: int

    def check(self, item: WeightedDimensionTemplate) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDimensionTemplateExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDimensionTemplate) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class WeightedDimensionTemplateRequiredCodeRule:
    message: str

    def check(self, item: WeightedDimensionTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDimensionTemplateAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: WeightedDimensionTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is unknown"]
        return []


@dataclass
class WeightedDimensionTemplateValidator:
    """Runs every rule of a weighted dimension template."""

    rules: list[WeightedDimensionTemplateRule]

    def validate(self, item: WeightedDimensionTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedDimensionTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDimensionTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_dimension_template_validator() -> WeightedDimensionTemplateValidator:
    return WeightedDimensionTemplateValidator(
        rules=[WeightedDimensionTemplateGraceDaysRangeRule(min=64, max=3600), WeightedDimensionTemplateRequiredTitleRule(message="weighted dimension template needs a value"), WeightedDimensionTemplateFeatureNameLengthRule(max_length=120), WeightedDimensionTemplateExpiresAtRangeRule(min=32, max=80), WeightedDimensionTemplateRequiredCodeRule(message="weighted dimension template needs this field"), WeightedDimensionTemplateAllowedCategoryRule(allowed=["regional", "legacy", "adaptive"])],
    )


class WeightedDimensionTemplateStore(Protocol):
    """Keeps weighted dimension templates by code."""

    def find(self, code: str) -> WeightedDimensionTemplate | None: ...

    def save(self, item: WeightedDimensionTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDimensionTemplate]: ...


@dataclass
class MemoryWeightedDimensionTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDimensionTemplate]
    order: list[str]

    def find(self, code: str) -> WeightedDimensionTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDimensionTemplate) -> None:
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

    def list(self) -> list[WeightedDimensionTemplate]:
        out: list[WeightedDimensionTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dimension_template_store() -> WeightedDimensionTemplateStore:
    return MemoryWeightedDimensionTemplateStore(items={}, order=[])


@dataclass
class CachedWeightedDimensionTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDimensionTemplateStore
    entries: dict[str, WeightedDimensionTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDimensionTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDimensionTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDimensionTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDimensionTemplate]:
        return self.inner.list()


def new_cached_weighted_dimension_template_store(
    inner: MemoryWeightedDimensionTemplateStore,
    ttl: int,
    clock: Clock,
) -> WeightedDimensionTemplateStore:
    return CachedWeightedDimensionTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDimensionTemplateQuery:
    """Selects weighted dimension templates. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDimensionTemplate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDimensionTemplate]) -> list[WeightedDimensionTemplate]:
        matched: list[WeightedDimensionTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dimension_templates(
    store: WeightedDimensionTemplateStore,
    query: WeightedDimensionTemplateQuery,
) -> list[WeightedDimensionTemplate]:
    return query.apply(store.list())


class WeightedDimensionTemplateFactor(Protocol):
    """One step of the weighted dimension template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDimensionTemplate, value: float) -> float: ...


@dataclass
class SourceWeightedDimensionTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: WeightedDimensionTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedDimensionTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedDimensionTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedDimensionTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedDimensionTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedDimensionTemplateRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: WeightedDimensionTemplate, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedWeightedDimensionTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDimensionTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDimensionTemplateEngine:
    """Runs the weighted dimension template steps in order and keeps a trace of each."""

    steps: list[WeightedDimensionTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedDimensionTemplate) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[WeightedDimensionTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_dimension_template_engine(flags: Registry) -> WeightedDimensionTemplateEngine:
    return WeightedDimensionTemplateEngine(
        steps=[SourceWeightedDimensionTemplateAdjuster(factors={"online": 0.89}), MinimumWeightedDimensionTemplateAdjuster(minimum=31.4), RoundingWeightedDimensionTemplateAdjuster(step=0.1), WeightedDimensionTemplateRetriesOffsetAdjuster(weight=1.76), FlaggedWeightedDimensionTemplateAdjuster(flags=flags, flag="weighted-dimension-template-regional", percent=3.2)],
        trace=[],
        floor=2.2,
        ceiling=69642.0,
    )


@dataclass
class WeightedDimensionTemplateView:
    """How screens and exports show a weighted dimension template."""

    code: str
    title: str
    expires_at: str
    retries: str
    source_text: str
    feature_name: str
    grace_days: str
    category: str
    status_label: str


def to_weighted_dimension_template_view(item: WeightedDimensionTemplate) -> WeightedDimensionTemplateView:
    return WeightedDimensionTemplateView(
        code=item.code,
        title=item.title,
        expires_at=str(item.expires_at),
        retries=str(item.retries),
        source_text=item.source,
        feature_name=item.feature_name,
        grace_days=str(item.grace_days),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_dimension_template_views(
    items: list[WeightedDimensionTemplate],
) -> list[WeightedDimensionTemplateView]:
    views: list[WeightedDimensionTemplateView] = []
    for item in items:
        views.append(to_weighted_dimension_template_view(item))
    return views


def sum_weighted_dimension_template_view(view: WeightedDimensionTemplateView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_retries = int(view.retries)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_expires_at) + float(parsed_retries) + float(parsed_grace_days)


@dataclass
class WeightedDimensionTemplateReport:
    """Totals of weighted dimension templates by source."""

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


def build_weighted_dimension_template_report(
    title: str,
    items: list[WeightedDimensionTemplate],
    clock: Clock,
) -> WeightedDimensionTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedDimensionTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_dimension_template(score: float) -> str:
    """Names the band a weighted dimension template score falls in."""
    if score < 34.1:
        return "watch"
    if score < 93.1:
        return "minimal"
    return "ok"


def normalize_weighted_dimension_template_code(code: str) -> str:
    """Puts a weighted dimension template code in its canonical WDT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDT-"):
        return clean
    return f"WDT-{clean.replace(' ', '-')}"


def summarize_dimension_segments_for_template(items: list[DimensionSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_weighted_dimension_templates_from_segment(
    items: list[DimensionSegment],
) -> list[WeightedDimensionTemplate]:
    out: list[WeightedDimensionTemplate] = []
    for item in items:
        derived = new_weighted_dimension_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_weighted_dimension_template(item: WeightedDimensionTemplate) -> str:
    return classify_weighted_dimension_plan(item.weighted_value())
