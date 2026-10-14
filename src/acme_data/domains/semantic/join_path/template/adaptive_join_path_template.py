"""Adaptive join path templates: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.variance.dimension_claim import DimensionClaim
from acme_data.domains.semantic.dimension.variance.strict_dimension_variance import (
    normalize_strict_dimension_variance_code,
)
from acme_data.domains.semantic.query_plan.claim.query_plan_claim import QueryPlanClaim
from acme_data.domains.semantic.query_plan.claim.tiered_query_plan_batch import classify_tiered_query_plan_batch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveJoinPathTemplateStatus(StrEnum):
    """Where a adaptive join path template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveJoinPathTemplate:
    """One adaptive join path template, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    owner_id: str
    maximum: float
    updated_at: int
    status: AdaptiveJoinPathTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveJoinPathTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveJoinPathTemplateStatus) -> bool:
        match self.status:
            case AdaptiveJoinPathTemplateStatus.OPEN:
                return next_ == AdaptiveJoinPathTemplateStatus.IN_REVIEW
            case AdaptiveJoinPathTemplateStatus.IN_REVIEW:
                match next_:
                    case AdaptiveJoinPathTemplateStatus.RESOLVED | AdaptiveJoinPathTemplateStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveJoinPathTemplateStatus.RESOLVED:
                return next_ == AdaptiveJoinPathTemplateStatus.REOPENED or next_ == AdaptiveJoinPathTemplateStatus.ARCHIVED
            case AdaptiveJoinPathTemplateStatus.REOPENED:
                return next_ == AdaptiveJoinPathTemplateStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveJoinPathTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive join path template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.updated_at) - self.maximum, 2)

    def copy(self) -> AdaptiveJoinPathTemplate:
        return AdaptiveJoinPathTemplate(
            code=self.code,
            label=self.label,
            title=self.title,
            owner_id=self.owner_id,
            maximum=self.maximum,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_join_path_template(code: str, label: str) -> AdaptiveJoinPathTemplate:
    """Starts a adaptive join path template in status open."""
    return AdaptiveJoinPathTemplate(
        code=code,
        label=label,
        title="",
        owner_id="",
        maximum=0.0,
        updated_at=0,
        status=AdaptiveJoinPathTemplateStatus.OPEN,
    )


class AdaptiveJoinPathTemplateRule(Protocol):
    """A rule a adaptive join path template must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveJoinPathTemplate) -> list[str]: ...


@dataclass
class AdaptiveJoinPathTemplateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveJoinPathTemplate) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveJoinPathTemplateTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveJoinPathTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveJoinPathTemplateCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveJoinPathTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveJoinPathTemplateValidator:
    """Runs every rule of a adaptive join path template."""

    rules: list[AdaptiveJoinPathTemplateRule]

    def validate(self, item: AdaptiveJoinPathTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveJoinPathTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveJoinPathTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_join_path_template_validator() -> AdaptiveJoinPathTemplateValidator:
    return AdaptiveJoinPathTemplateValidator(
        rules=[AdaptiveJoinPathTemplateUpdatedAtRangeRule(min=32, max=80), AdaptiveJoinPathTemplateTitleLengthRule(max_length=32), AdaptiveJoinPathTemplateCodeLengthRule(max_length=64)],
    )


class AdaptiveJoinPathTemplateStore(Protocol):
    """Keeps adaptive join path templates by code."""

    def find(self, code: str) -> AdaptiveJoinPathTemplate | None: ...

    def save(self, item: AdaptiveJoinPathTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveJoinPathTemplate]: ...


@dataclass
class MemoryAdaptiveJoinPathTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveJoinPathTemplate]
    order: list[str]

    def find(self, code: str) -> AdaptiveJoinPathTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveJoinPathTemplate) -> None:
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

    def list(self) -> list[AdaptiveJoinPathTemplate]:
        out: list[AdaptiveJoinPathTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_join_path_template_store() -> AdaptiveJoinPathTemplateStore:
    return MemoryAdaptiveJoinPathTemplateStore(items={}, order=[])


@dataclass
class CachedAdaptiveJoinPathTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveJoinPathTemplateStore
    entries: dict[str, AdaptiveJoinPathTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveJoinPathTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveJoinPathTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveJoinPathTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveJoinPathTemplate]:
        return self.inner.list()


def new_cached_adaptive_join_path_template_store(
    inner: MemoryAdaptiveJoinPathTemplateStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveJoinPathTemplateStore:
    return CachedAdaptiveJoinPathTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveJoinPathTemplateQuery:
    """Selects adaptive join path templates. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveJoinPathTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveJoinPathTemplate]) -> list[AdaptiveJoinPathTemplate]:
        matched: list[AdaptiveJoinPathTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_join_path_templates(
    store: AdaptiveJoinPathTemplateStore,
    query: AdaptiveJoinPathTemplateQuery,
) -> list[AdaptiveJoinPathTemplate]:
    return query.apply(store.list())


class AdaptiveJoinPathTemplateFactor(Protocol):
    """One step of the adaptive join path template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveJoinPathTemplate, value: float) -> float: ...


@dataclass
class MinimumAdaptiveJoinPathTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveJoinPathTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveJoinPathTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveJoinPathTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelAdaptiveJoinPathTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveJoinPathTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveJoinPathTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveJoinPathTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveJoinPathTemplateEngine:
    """Runs the adaptive join path template steps in order and keeps a trace of each."""

    steps: list[AdaptiveJoinPathTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveJoinPathTemplate) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveJoinPathTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_join_path_template_engine(flags: Registry) -> AdaptiveJoinPathTemplateEngine:
    return AdaptiveJoinPathTemplateEngine(
        steps=[MinimumAdaptiveJoinPathTemplateAdjuster(minimum=44.4), FlaggedAdaptiveJoinPathTemplateAdjuster(flags=flags, flag="adaptive-join-path-template-primary", percent=-9.7), LabelAdaptiveJoinPathTemplateAdjuster(factors={"south": 1.33}), RoundingAdaptiveJoinPathTemplateAdjuster(step=0.05)],
        trace=[],
        floor=2.5,
        ceiling=58071.6,
    )


@dataclass
class AdaptiveJoinPathTemplateDesk:
    """Moves adaptive join path templates through their life cycle and keeps a journal of what it did."""

    store: AdaptiveJoinPathTemplateStore
    validator: AdaptiveJoinPathTemplateValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveJoinPathTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path template {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveJoinPathTemplateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveJoinPathTemplateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path template {code} not found")
        result = self.engine.run(item)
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


def new_adaptive_join_path_template_desk(
    store: AdaptiveJoinPathTemplateStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveJoinPathTemplateDesk:
    return AdaptiveJoinPathTemplateDesk(
        store=store,
        validator=default_adaptive_join_path_template_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_join_path_template_engine(flags),
    )


def probe_adaptive_join_path_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-join-path-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_adaptive_join_path_template(score: float) -> str:
    """Names the band a adaptive join path template score falls in."""
    if score < 39.7:
        return "watch"
    if score < 62.2:
        return "ok"
    if score < 71.3:
        return "elevated"
    if score < 97.8:
        return "low"
    return "critical"


def summarize_dimension_claims_for_template(items: list[DimensionClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_adaptive_join_path_templates_from_claim(items: list[DimensionClaim]) -> list[AdaptiveJoinPathTemplate]:
    out: list[AdaptiveJoinPathTemplate] = []
    for item in items:
        derived = new_adaptive_join_path_template(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_adaptive_join_path_template(item: AdaptiveJoinPathTemplate) -> str:
    return normalize_strict_dimension_variance_code(item.code)


def summarize_query_plan_claims_for_template(items: list[QueryPlanClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_adaptive_join_path_templates_from_claim_extra(
    items: list[QueryPlanClaim],
) -> list[AdaptiveJoinPathTemplate]:
    out: list[AdaptiveJoinPathTemplate] = []
    for item in items:
        derived = new_adaptive_join_path_template(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_adaptive_join_path_template(item: AdaptiveJoinPathTemplate) -> str:
    return classify_tiered_query_plan_batch(item.adjusted_value())
