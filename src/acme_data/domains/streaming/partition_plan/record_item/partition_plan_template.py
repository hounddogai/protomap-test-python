"""Partition plan templates: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.claim.consumer_lag_rule import classify_consumer_lag_rule
from acme_data.domains.streaming.consumer_lag.claim.consumer_lag_variance import ConsumerLagVariance
from acme_data.domains.streaming.partition_plan.claim.partition_plan_draft import partition_plan_draft_bucket
from acme_data.domains.streaming.partition_plan.claim.partition_plan_estimate import PartitionPlanEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PartitionPlanTemplateStatus(StrEnum):
    """Where a partition plan template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanTemplate:
    """One partition plan template, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    accuracy: float
    title: str
    rate: float
    currency: str
    freshness_hours: int
    row_count: int
    maximum: float
    watermark: int
    status: PartitionPlanTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanTemplateStatus) -> bool:
        match self.status:
            case PartitionPlanTemplateStatus.PROPOSED:
                match next_:
                    case PartitionPlanTemplateStatus.APPROVED | PartitionPlanTemplateStatus.WITHDRAWN:
                        return True
                return False
            case PartitionPlanTemplateStatus.APPROVED:
                return next_ == PartitionPlanTemplateStatus.WITHDRAWN
            case PartitionPlanTemplateStatus.REJECTED:
                match next_:
                    case PartitionPlanTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(self.rate * self.maximum, 2)

    def copy(self) -> PartitionPlanTemplate:
        return PartitionPlanTemplate(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            title=self.title,
            rate=self.rate,
            currency=self.currency,
            freshness_hours=self.freshness_hours,
            row_count=self.row_count,
            maximum=self.maximum,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_partition_plan_template(code: str, label: str) -> PartitionPlanTemplate:
    """Starts a partition plan template in status proposed."""
    return PartitionPlanTemplate(
        code=code,
        label=label,
        grace_days=0,
        accuracy=0.0,
        title="",
        rate=0.0,
        currency="",
        freshness_hours=0,
        row_count=0,
        maximum=0.0,
        watermark=0,
        status=PartitionPlanTemplateStatus.PROPOSED,
    )


class PartitionPlanTemplateRule(Protocol):
    """A rule a partition plan template must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanTemplate) -> list[str]: ...


@dataclass
class PartitionPlanTemplateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanTemplate) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanTemplateCurrencyLengthRule:
    max_length: int

    def check(self, item: PartitionPlanTemplate) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanTemplateLabelLengthRule:
    max_length: int

    def check(self, item: PartitionPlanTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanTemplateValidator:
    """Runs every rule of a partition plan template."""

    rules: list[PartitionPlanTemplateRule]

    def validate(self, item: PartitionPlanTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_template_validator() -> PartitionPlanTemplateValidator:
    return PartitionPlanTemplateValidator(
        rules=[PartitionPlanTemplateFreshnessHoursRangeRule(min=32, max=255), PartitionPlanTemplateCurrencyLengthRule(max_length=3600), PartitionPlanTemplateLabelLengthRule(max_length=120)],
    )


class PartitionPlanTemplateStore(Protocol):
    """Keeps partition plan templates by code."""

    def find(self, code: str) -> PartitionPlanTemplate | None: ...

    def save(self, item: PartitionPlanTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanTemplate]: ...


@dataclass
class MemoryPartitionPlanTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanTemplate]
    order: list[str]

    def find(self, code: str) -> PartitionPlanTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanTemplate) -> None:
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

    def list(self) -> list[PartitionPlanTemplate]:
        out: list[PartitionPlanTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_template_store() -> PartitionPlanTemplateStore:
    return MemoryPartitionPlanTemplateStore(items={}, order=[])


@dataclass
class CachedPartitionPlanTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanTemplateStore
    entries: dict[str, PartitionPlanTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanTemplate]:
        return self.inner.list()


def new_cached_partition_plan_template_store(
    inner: MemoryPartitionPlanTemplateStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanTemplateStore:
    return CachedPartitionPlanTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanTemplateQuery:
    """Selects partition plan templates. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanTemplate]) -> list[PartitionPlanTemplate]:
        matched: list[PartitionPlanTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_templates(
    store: PartitionPlanTemplateStore,
    query: PartitionPlanTemplateQuery,
) -> list[PartitionPlanTemplate]:
    return query.apply(store.list())


class PartitionPlanTemplateStep(Protocol):
    """One step of the partition plan template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanTemplate, value: float) -> float: ...


@dataclass
class PercentPartitionPlanTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPartitionPlanTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPartitionPlanTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPartitionPlanTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPartitionPlanTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PartitionPlanTemplateAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: PartitionPlanTemplate, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class PartitionPlanTemplateEngine:
    """Runs the partition plan template steps in order and keeps a trace of each."""

    steps: list[PartitionPlanTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanTemplate) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[PartitionPlanTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_template_engine(flags: Registry) -> PartitionPlanTemplateEngine:
    return PartitionPlanTemplateEngine(
        steps=[PercentPartitionPlanTemplateAdjuster(percent=-13.9), FlaggedPartitionPlanTemplateAdjuster(flags=flags, flag="partition-plan-template-batched", percent=-1.7), TieredPartitionPlanTemplateAdjuster(bounds=[4149.0, 4433.0, 9922.0], rates=[0.89, 0.97, 0.99]), RoundingPartitionPlanTemplateAdjuster(step=0.5), MinimumPartitionPlanTemplateAdjuster(minimum=46.9), PartitionPlanTemplateAccuracyOffsetAdjuster(weight=1.42)],
        trace=[],
        floor=0.2,
        ceiling=28076.7,
    )


@dataclass
class PartitionPlanTemplateView:
    """How screens and exports show a partition plan template."""

    code_text: str
    label: str
    grace_days: str
    accuracy: str
    title: str
    rate: str
    currency: str
    freshness_hours: str
    row_count_text: str
    maximum: str
    watermark: str
    status_label: str


def to_partition_plan_template_view(item: PartitionPlanTemplate) -> PartitionPlanTemplateView:
    return PartitionPlanTemplateView(
        code_text=item.code,
        label=item.label,
        grace_days=str(item.grace_days),
        accuracy=format(item.accuracy, ".2f"),
        title=item.title,
        rate=format(item.rate, ".2f"),
        currency=item.currency,
        freshness_hours=str(item.freshness_hours),
        row_count_text=str(item.row_count),
        maximum=format(item.maximum, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_template_views(items: list[PartitionPlanTemplate]) -> list[PartitionPlanTemplateView]:
    views: list[PartitionPlanTemplateView] = []
    for item in items:
        views.append(to_partition_plan_template_view(item))
    return views


def sum_partition_plan_template_view(view: PartitionPlanTemplateView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_accuracy = float(view.accuracy)
    parsed_rate = float(view.rate)
    return float(parsed_grace_days) + parsed_accuracy + parsed_rate


@dataclass
class PartitionPlanTemplateWorkflow:
    """Moves partition plan templates through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanTemplateStore
    validator: PartitionPlanTemplateValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan template {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanTemplateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanTemplateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan template {code} not found")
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


def new_partition_plan_template_workflow(
    store: PartitionPlanTemplateStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanTemplateWorkflow:
    return PartitionPlanTemplateWorkflow(
        store=store,
        validator=default_partition_plan_template_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_template_engine(flags),
    )


def partition_plan_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99711.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99711.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_partition_plan_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_partition_plan_template(score: float) -> str:
    """Names the band a partition plan template score falls in."""
    if score < 4.3:
        return "high"
    if score < 15.0:
        return "critical"
    if score < 78.7:
        return "medium"
    return "minimal"


def summarize_partition_plan_estimates_for_template(items: list[PartitionPlanEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_partition_plan_templates_from_estimate(
    items: list[PartitionPlanEstimate],
) -> list[PartitionPlanTemplate]:
    out: list[PartitionPlanTemplate] = []
    for item in items:
        derived = new_partition_plan_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_partition_plan_template(item: PartitionPlanTemplate) -> str:
    return partition_plan_draft_bucket(item.adjusted_total())


def summarize_consumer_lag_variances_for_template(items: list[ConsumerLagVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_partition_plan_templates_from_variance(items: list[ConsumerLagVariance]) -> list[PartitionPlanTemplate]:
    out: list[PartitionPlanTemplate] = []
    for item in items:
        derived = new_partition_plan_template(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_partition_plan_template_extra(item: PartitionPlanTemplate) -> str:
    return classify_consumer_lag_rule(item.adjusted_total())
