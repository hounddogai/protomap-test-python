"""Seasonal topic templates: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.seasonal_letter_audit.default_dead_letter_audit import (
    DefaultDeadLetterAudit,
    classify_default_dead_letter_audit,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalTopicTemplateStatus(StrEnum):
    """Where a seasonal topic template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalTopicTemplate:
    """One seasonal topic template, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    budget: float
    ends_at: int
    checksum: str
    grace_days: int
    accuracy: float
    active: bool
    status: SeasonalTopicTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTopicTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTopicTemplateStatus) -> bool:
        match self.status:
            case SeasonalTopicTemplateStatus.CREATED:
                match next_:
                    case SeasonalTopicTemplateStatus.VALIDATED:
                        return True
                return False
            case SeasonalTopicTemplateStatus.VALIDATED:
                return next_ == SeasonalTopicTemplateStatus.PUBLISHED or next_ == SeasonalTopicTemplateStatus.RETIRED
            case SeasonalTopicTemplateStatus.PUBLISHED:
                return next_ == SeasonalTopicTemplateStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalTopicTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal topic template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(self.accuracy - float(self.ends_at), 2)

    def copy(self) -> SeasonalTopicTemplate:
        return SeasonalTopicTemplate(
            code=self.code,
            title=self.title,
            notes=self.notes,
            budget=self.budget,
            ends_at=self.ends_at,
            checksum=self.checksum,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_topic_template(code: str, title: str) -> SeasonalTopicTemplate:
    """Starts a seasonal topic template in status created."""
    return SeasonalTopicTemplate(
        code=code,
        title=title,
        notes="",
        budget=0.0,
        ends_at=0,
        checksum="",
        grace_days=0,
        accuracy=0.0,
        active=False,
        status=SeasonalTopicTemplateStatus.CREATED,
    )


class SeasonalTopicTemplateRule(Protocol):
    """A rule a seasonal topic template must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTopicTemplate) -> list[str]: ...


@dataclass
class SeasonalTopicTemplateRequiredCodeRule:
    message: str

    def check(self, item: SeasonalTopicTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTopicTemplateRequiredNotesRule:
    message: str

    def check(self, item: SeasonalTopicTemplate) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTopicTemplateActiveGuardRule:
    limit: float

    def check(self, item: SeasonalTopicTemplate) -> list[str]:
        if item.active and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalTopicTemplateCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalTopicTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalTopicTemplateValidator:
    """Runs every rule of a seasonal topic template."""

    rules: list[SeasonalTopicTemplateRule]

    def validate(self, item: SeasonalTopicTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalTopicTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTopicTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_topic_template_validator() -> SeasonalTopicTemplateValidator:
    return SeasonalTopicTemplateValidator(
        rules=[SeasonalTopicTemplateRequiredCodeRule(message="seasonal topic template needs this field"), SeasonalTopicTemplateRequiredNotesRule(message="seasonal topic template needs a value"), SeasonalTopicTemplateActiveGuardRule(limit=6.7), SeasonalTopicTemplateCodePrefixRule(prefix="ACM")],
    )


class SeasonalTopicTemplateStore(Protocol):
    """Keeps seasonal topic templates by code."""

    def find(self, code: str) -> SeasonalTopicTemplate | None: ...

    def save(self, item: SeasonalTopicTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalTopicTemplate]: ...


@dataclass
class MemorySeasonalTopicTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalTopicTemplate]
    order: list[str]

    def find(self, code: str) -> SeasonalTopicTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalTopicTemplate) -> None:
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

    def list(self) -> list[SeasonalTopicTemplate]:
        out: list[SeasonalTopicTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_topic_template_store() -> SeasonalTopicTemplateStore:
    return MemorySeasonalTopicTemplateStore(items={}, order=[])


@dataclass
class CachedSeasonalTopicTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalTopicTemplateStore
    entries: dict[str, SeasonalTopicTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalTopicTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalTopicTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalTopicTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalTopicTemplate]:
        return self.inner.list()


def new_cached_seasonal_topic_template_store(
    inner: MemorySeasonalTopicTemplateStore,
    ttl: int,
    clock: Clock,
) -> SeasonalTopicTemplateStore:
    return CachedSeasonalTopicTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalTopicTemplateQuery:
    """Selects seasonal topic templates. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalTopicTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalTopicTemplate]) -> list[SeasonalTopicTemplate]:
        matched: list[SeasonalTopicTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_topic_templates(
    store: SeasonalTopicTemplateStore,
    query: SeasonalTopicTemplateQuery,
) -> list[SeasonalTopicTemplate]:
    return query.apply(store.list())


class SeasonalTopicTemplateStep(Protocol):
    """One step of the seasonal topic template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalTopicTemplate, value: float) -> float: ...


@dataclass
class RoundingSeasonalTopicTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalTopicTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleSeasonalTopicTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalTopicTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalTopicTemplateEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: SeasonalTopicTemplate, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredSeasonalTopicTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalTopicTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalTopicTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalTopicTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalTopicTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalTopicTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalTopicTemplateEngine:
    """Runs the seasonal topic template steps in order and keeps a trace of each."""

    steps: list[SeasonalTopicTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalTopicTemplate) -> float:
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

    def evaluate_all(self, items: list[SeasonalTopicTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_topic_template_engine() -> SeasonalTopicTemplateEngine:
    return SeasonalTopicTemplateEngine(
        steps=[RoundingSeasonalTopicTemplateAdjuster(step=0.5), TitleSeasonalTopicTemplateAdjuster(factors={"south": 1.08}), SeasonalTopicTemplateEndsAtOffsetAdjuster(weight=0.74), TieredSeasonalTopicTemplateAdjuster(bounds=[2167.0, 7567.0, 7731.0, 8973.0], rates=[1.02, 0.93, 1.12, 0.81]), PercentSeasonalTopicTemplateAdjuster(percent=-22.4), MinimumSeasonalTopicTemplateAdjuster(minimum=21.8)],
        trace=[],
        floor=0.5,
        ceiling=87419.1,
    )


def seasonal_topic_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_seasonal_topic_template(score: float) -> str:
    """Names the band a seasonal topic template score falls in."""
    if score < 7.5:
        return "critical"
    if score < 10.5:
        return "high"
    if score < 31.5:
        return "minimal"
    if score < 49.0:
        return "elevated"
    return "ok"


def probe_seasonal_topic_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-topic-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_topic_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31992.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31992.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_dead_letter_audits_for_template(items: list[DefaultDeadLetterAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_seasonal_topic_templates_from_audit(items: list[DefaultDeadLetterAudit]) -> list[SeasonalTopicTemplate]:
    out: list[SeasonalTopicTemplate] = []
    for item in items:
        derived = new_seasonal_topic_template(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_seasonal_topic_template(item: SeasonalTopicTemplate) -> str:
    return classify_default_dead_letter_audit(item.adjusted_load())
