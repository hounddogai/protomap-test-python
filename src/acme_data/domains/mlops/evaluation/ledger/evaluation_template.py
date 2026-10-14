"""Evaluation templates: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.quota.feature_view_allocation import feature_view_allocation_bucket
from acme_data.domains.mlops.feature_view.quota.feature_view_quota import FeatureViewQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationTemplateStatus(StrEnum):
    """Where a evaluation template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class EvaluationTemplate:
    """A evaluation template. Its code is unique within a tenant."""

    code: str
    title: str
    label: str
    floor_value: float
    country: str
    sample_rate: float
    owner_team: str
    priority: int
    maximum: float
    capacity: int
    status: EvaluationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: EvaluationTemplateStatus) -> bool:
        match self.status:
            case EvaluationTemplateStatus.CREATED:
                return next_ == EvaluationTemplateStatus.RETIRED
            case EvaluationTemplateStatus.VALIDATED:
                return next_ == EvaluationTemplateStatus.RETIRED
            case EvaluationTemplateStatus.PUBLISHED:
                match next_:
                    case EvaluationTemplateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'evaluation template'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.floor_value * float(self.priority), 2)

    def copy(self) -> EvaluationTemplate:
        return EvaluationTemplate(
            code=self.code,
            title=self.title,
            label=self.label,
            floor_value=self.floor_value,
            country=self.country,
            sample_rate=self.sample_rate,
            owner_team=self.owner_team,
            priority=self.priority,
            maximum=self.maximum,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_evaluation_template(code: str, title: str) -> EvaluationTemplate:
    """Starts a evaluation template in status created."""
    return EvaluationTemplate(
        code=code,
        title=title,
        label="",
        floor_value=0.0,
        country="",
        sample_rate=0.0,
        owner_team="",
        priority=0,
        maximum=0.0,
        capacity=0,
        status=EvaluationTemplateStatus.CREATED,
    )


class EvaluationTemplateRule(Protocol):
    """A rule a evaluation template must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationTemplate) -> list[str]: ...


@dataclass
class EvaluationTemplateMaximumRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationTemplate) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class EvaluationTemplateRequiredCountryRule:
    message: str

    def check(self, item: EvaluationTemplate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationTemplateLabelLengthRule:
    max_length: int

    def check(self, item: EvaluationTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationTemplateRequiredCodeRule:
    message: str

    def check(self, item: EvaluationTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationTemplateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationTemplate) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationTemplateTitleLengthRule:
    max_length: int

    def check(self, item: EvaluationTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationTemplateValidator:
    """Runs every rule of a evaluation template."""

    rules: list[EvaluationTemplateRule]

    def validate(self, item: EvaluationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_template_validator() -> EvaluationTemplateValidator:
    return EvaluationTemplateValidator(
        rules=[EvaluationTemplateMaximumRangeRule(min=5.8, max=2101.8), EvaluationTemplateRequiredCountryRule(message="evaluation template needs an entry"), EvaluationTemplateLabelLengthRule(max_length=86400), EvaluationTemplateRequiredCodeRule(message="evaluation template needs this field"), EvaluationTemplateFloorValueRangeRule(min=6.0, max=850.7), EvaluationTemplateTitleLengthRule(max_length=86400)],
    )


class EvaluationTemplateStore(Protocol):
    """Keeps evaluation templates by code."""

    def find(self, code: str) -> EvaluationTemplate | None: ...

    def save(self, item: EvaluationTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationTemplate]: ...


@dataclass
class MemoryEvaluationTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationTemplate]
    order: list[str]

    def find(self, code: str) -> EvaluationTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationTemplate) -> None:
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

    def list(self) -> list[EvaluationTemplate]:
        out: list[EvaluationTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_template_store() -> EvaluationTemplateStore:
    return MemoryEvaluationTemplateStore(items={}, order=[])


@dataclass
class CachedEvaluationTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationTemplateStore
    entries: dict[str, EvaluationTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationTemplate]:
        return self.inner.list()


def new_cached_evaluation_template_store(
    inner: MemoryEvaluationTemplateStore,
    ttl: int,
    clock: Clock,
) -> EvaluationTemplateStore:
    return CachedEvaluationTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationTemplateQuery:
    """Selects evaluation templates. Empty fields match all."""

    country: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationTemplate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationTemplate]) -> list[EvaluationTemplate]:
        matched: list[EvaluationTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_templates(
    store: EvaluationTemplateStore,
    query: EvaluationTemplateQuery,
) -> list[EvaluationTemplate]:
    return query.apply(store.list())


class EvaluationTemplateModifier(Protocol):
    """One step of the evaluation template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationTemplate, value: float) -> float: ...


@dataclass
class MinimumEvaluationTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryEvaluationTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: EvaluationTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedEvaluationTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingEvaluationTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class EvaluationTemplateFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: EvaluationTemplate, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class EvaluationTemplateEngine:
    """Runs the evaluation template steps in order and keeps a trace of each."""

    steps: list[EvaluationTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationTemplate) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_template_engine(flags: Registry) -> EvaluationTemplateEngine:
    return EvaluationTemplateEngine(
        steps=[MinimumEvaluationTemplateAdjuster(minimum=39.3), CountryEvaluationTemplateAdjuster(factors={"east": 0.74}), FlaggedEvaluationTemplateAdjuster(flags=flags, flag="evaluation-template-primary", percent=8.4), RoundingEvaluationTemplateAdjuster(step=5.0), EvaluationTemplateFloorValueOffsetAdjuster(weight=0.04)],
        trace=[],
        floor=3.1,
        ceiling=86707.8,
    )


@dataclass
class EvaluationTemplateReport:
    """Totals of evaluation templates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_evaluation_template_report(
    title: str,
    items: list[EvaluationTemplate],
    clock: Clock,
) -> EvaluationTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class EvaluationTemplateCoordinator:
    """Moves evaluation templates through their life cycle and keeps a journal of what it did."""

    store: EvaluationTemplateStore
    validator: EvaluationTemplateValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation template {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationTemplateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationTemplateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation template {code} not found")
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


def new_evaluation_template_coordinator(
    store: EvaluationTemplateStore,
    clock: Clock,
    flags: Registry,
) -> EvaluationTemplateCoordinator:
    return EvaluationTemplateCoordinator(
        store=store,
        validator=default_evaluation_template_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_template_engine(flags),
    )


def evaluation_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def evaluation_template_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_feature_view_quotas_for_template(items: list[FeatureViewQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_evaluation_templates_from_quota(items: list[FeatureViewQuota]) -> list[EvaluationTemplate]:
    out: list[EvaluationTemplate] = []
    for item in items:
        derived = new_evaluation_template(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_evaluation_template(item: EvaluationTemplate) -> str:
    return feature_view_allocation_bucket(item.weighted_load())
