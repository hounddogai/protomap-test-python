"""Weighted consumer lag templates: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_entry.lenient_partition_plan_quota import (
    LenientPartitionPlanQuota,
)
from acme_data.domains.streaming.partition_plan.plan_entry.partition_plan_baseline import (
    partition_plan_baseline_weight,
)
from acme_data.domains.streaming.topic.tier.weighted_topic_review import (
    WeightedTopicReview,
    classify_weighted_topic_review,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedConsumerLagTemplateStatus(StrEnum):
    """Where a weighted consumer lag template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedConsumerLagTemplate:
    """One weighted consumer lag template, with what the planners need to act on it."""

    code: str
    title: str
    accuracy: float
    source: str
    duration_minutes: int
    status: WeightedConsumerLagTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsumerLagTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsumerLagTemplateStatus) -> bool:
        match self.status:
            case WeightedConsumerLagTemplateStatus.IDLE:
                return next_ == WeightedConsumerLagTemplateStatus.DRAINING or next_ == WeightedConsumerLagTemplateStatus.STOPPED
            case WeightedConsumerLagTemplateStatus.WARMING:
                return next_ == WeightedConsumerLagTemplateStatus.DRAINING or next_ == WeightedConsumerLagTemplateStatus.STOPPED
            case WeightedConsumerLagTemplateStatus.READY:
                match next_:
                    case WeightedConsumerLagTemplateStatus.DRAINING | WeightedConsumerLagTemplateStatus.STOPPED:
                        return True
                return False
            case WeightedConsumerLagTemplateStatus.DRAINING:
                return next_ == WeightedConsumerLagTemplateStatus.STOPPED
        return False

    def move_to(self, next_: WeightedConsumerLagTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consumer lag template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.duration_minutes) - self.accuracy, 2)

    def copy(self) -> WeightedConsumerLagTemplate:
        return WeightedConsumerLagTemplate(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            source=self.source,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_consumer_lag_template(code: str, title: str) -> WeightedConsumerLagTemplate:
    """Starts a weighted consumer lag template in status idle."""
    return WeightedConsumerLagTemplate(
        code=code,
        title=title,
        accuracy=0.0,
        source="",
        duration_minutes=0,
        status=WeightedConsumerLagTemplateStatus.IDLE,
    )


class WeightedConsumerLagTemplateRule(Protocol):
    """A rule a weighted consumer lag template must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsumerLagTemplate) -> list[str]: ...


@dataclass
class WeightedConsumerLagTemplateAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedConsumerLagTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class WeightedConsumerLagTemplateDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConsumerLagTemplate) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class WeightedConsumerLagTemplateSourceLengthRule:
    max_length: int

    def check(self, item: WeightedConsumerLagTemplate) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsumerLagTemplateRequiredSourceRule:
    message: str

    def check(self, item: WeightedConsumerLagTemplate) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsumerLagTemplateCodeLengthRule:
    max_length: int

    def check(self, item: WeightedConsumerLagTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsumerLagTemplateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: WeightedConsumerLagTemplate) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class WeightedConsumerLagTemplateValidator:
    """Runs every rule of a weighted consumer lag template."""

    rules: list[WeightedConsumerLagTemplateRule]

    def validate(self, item: WeightedConsumerLagTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedConsumerLagTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsumerLagTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consumer_lag_template_validator() -> WeightedConsumerLagTemplateValidator:
    return WeightedConsumerLagTemplateValidator(
        rules=[WeightedConsumerLagTemplateAllowedTitleRule(allowed=["regional", "manual"]), WeightedConsumerLagTemplateDurationMinutesRangeRule(min=16, max=16), WeightedConsumerLagTemplateSourceLengthRule(max_length=80), WeightedConsumerLagTemplateRequiredSourceRule(message="weighted consumer lag template needs an entry"), WeightedConsumerLagTemplateCodeLengthRule(max_length=64), WeightedConsumerLagTemplateAccuracyRangeRule(min=6.0, max=874.4)],
    )


class WeightedConsumerLagTemplateStore(Protocol):
    """Keeps weighted consumer lag templates by code."""

    def find(self, code: str) -> WeightedConsumerLagTemplate | None: ...

    def save(self, item: WeightedConsumerLagTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConsumerLagTemplate]: ...


@dataclass
class MemoryWeightedConsumerLagTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConsumerLagTemplate]
    order: list[str]

    def find(self, code: str) -> WeightedConsumerLagTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConsumerLagTemplate) -> None:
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

    def list(self) -> list[WeightedConsumerLagTemplate]:
        out: list[WeightedConsumerLagTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_consumer_lag_template_store() -> WeightedConsumerLagTemplateStore:
    return MemoryWeightedConsumerLagTemplateStore(items={}, order=[])


@dataclass
class CachedWeightedConsumerLagTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConsumerLagTemplateStore
    entries: dict[str, WeightedConsumerLagTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConsumerLagTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConsumerLagTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConsumerLagTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConsumerLagTemplate]:
        return self.inner.list()


def new_cached_weighted_consumer_lag_template_store(
    inner: MemoryWeightedConsumerLagTemplateStore,
    ttl: int,
    clock: Clock,
) -> WeightedConsumerLagTemplateStore:
    return CachedWeightedConsumerLagTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConsumerLagTemplateQuery:
    """Selects weighted consumer lag templates. Empty fields match all."""

    source: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConsumerLagTemplate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConsumerLagTemplate]) -> list[WeightedConsumerLagTemplate]:
        matched: list[WeightedConsumerLagTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_consumer_lag_templates(
    store: WeightedConsumerLagTemplateStore,
    query: WeightedConsumerLagTemplateQuery,
) -> list[WeightedConsumerLagTemplate]:
    return query.apply(store.list())


class WeightedConsumerLagTemplateFactor(Protocol):
    """One step of the weighted consumer lag template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsumerLagTemplate, value: float) -> float: ...


@dataclass
class WeightedConsumerLagTemplateDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: WeightedConsumerLagTemplate, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class TieredWeightedConsumerLagTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedConsumerLagTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentWeightedConsumerLagTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedConsumerLagTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedConsumerLagTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedConsumerLagTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedWeightedConsumerLagTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConsumerLagTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedConsumerLagTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedConsumerLagTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedConsumerLagTemplateEngine:
    """Runs the weighted consumer lag template steps in order and keeps a trace of each."""

    steps: list[WeightedConsumerLagTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedConsumerLagTemplate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedConsumerLagTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_consumer_lag_template_engine(flags: Registry) -> WeightedConsumerLagTemplateEngine:
    return WeightedConsumerLagTemplateEngine(
        steps=[WeightedConsumerLagTemplateDurationMinutesOffsetAdjuster(weight=1.9), TieredWeightedConsumerLagTemplateAdjuster(bounds=[1019.0, 8129.0], rates=[1.1, 0.92]), PercentWeightedConsumerLagTemplateAdjuster(percent=-4.5), RoundingWeightedConsumerLagTemplateAdjuster(step=0.05), FlaggedWeightedConsumerLagTemplateAdjuster(flags=flags, flag="weighted-consumer-lag-template-adaptive", percent=-8.6), CapWeightedConsumerLagTemplateAdjuster(cap=23551.0)],
        trace=[],
        floor=4.2,
        ceiling=10149.9,
    )


@dataclass
class WeightedConsumerLagTemplateView:
    """How screens and exports show a weighted consumer lag template."""

    code: str
    title_text: str
    accuracy: str
    source_text: str
    duration_minutes_text: str
    status_label: str


def to_weighted_consumer_lag_template_view(item: WeightedConsumerLagTemplate) -> WeightedConsumerLagTemplateView:
    return WeightedConsumerLagTemplateView(
        code=item.code,
        title_text=item.title,
        accuracy=format(item.accuracy, ".2f"),
        source_text=item.source,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consumer_lag_template_views(
    items: list[WeightedConsumerLagTemplate],
) -> list[WeightedConsumerLagTemplateView]:
    views: list[WeightedConsumerLagTemplateView] = []
    for item in items:
        views.append(to_weighted_consumer_lag_template_view(item))
    return views


def sum_weighted_consumer_lag_template_view(view: WeightedConsumerLagTemplateView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_accuracy + float(parsed_duration_minutes)


@dataclass
class WeightedConsumerLagTemplateReport:
    """Totals of weighted consumer lag templates by source."""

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


def build_weighted_consumer_lag_template_report(
    title: str,
    items: list[WeightedConsumerLagTemplate],
    clock: Clock,
) -> WeightedConsumerLagTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedConsumerLagTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedConsumerLagTemplateManager:
    """Moves weighted consumer lag templates through their life cycle and keeps a journal of what it did."""

    store: WeightedConsumerLagTemplateStore
    validator: WeightedConsumerLagTemplateValidator
    clock: Clock
    journal: list[str]
    engine: WeightedConsumerLagTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag template {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedConsumerLagTemplateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedConsumerLagTemplateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag template {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_weighted_consumer_lag_template_manager(
    store: WeightedConsumerLagTemplateStore,
    clock: Clock,
    flags: Registry,
) -> WeightedConsumerLagTemplateManager:
    return WeightedConsumerLagTemplateManager(
        store=store,
        validator=default_weighted_consumer_lag_template_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_consumer_lag_template_engine(flags),
    )


def weighted_consumer_lag_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def weighted_consumer_lag_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_consumer_lag_template_code(code: str) -> str:
    """Puts a weighted consumer lag template code in its canonical WCLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCLT-"):
        return clean
    return f"WCLT-{clean.replace(' ', '-')}"


def weighted_consumer_lag_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_lenient_partition_plan_quotas_for_template(
    items: list[LenientPartitionPlanQuota],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_consumer_lag_templates_from_quota(
    items: list[LenientPartitionPlanQuota],
) -> list[WeightedConsumerLagTemplate]:
    out: list[WeightedConsumerLagTemplate] = []
    for item in items:
        derived = new_weighted_consumer_lag_template(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_weighted_consumer_lag_template(item: WeightedConsumerLagTemplate) -> float:
    return partition_plan_baseline_weight(3, True)


def summarize_weighted_topic_reviews_for_template(items: list[WeightedTopicReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_weighted_consumer_lag_templates_from_review(
    items: list[WeightedTopicReview],
) -> list[WeightedConsumerLagTemplate]:
    out: list[WeightedConsumerLagTemplate] = []
    for item in items:
        derived = new_weighted_consumer_lag_template(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_weighted_consumer_lag_template(item: WeightedConsumerLagTemplate) -> str:
    return classify_weighted_topic_review(item.projected_exposure())
