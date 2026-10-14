"""Seasonal topic drafts: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.digest.adaptive_schema_window import (
    AdaptiveSchemaWindow,
    adaptive_schema_window_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalTopicDraftStatus(StrEnum):
    """Where a seasonal topic draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalTopicDraft:
    """A seasonal topic draft. Its code is unique within a tenant."""

    code: str
    label: str
    external_ref: str
    channel: str
    created_at: int
    contact_email: str
    model_id: str
    column: str
    category: str
    status: SeasonalTopicDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTopicDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTopicDraftStatus) -> bool:
        match self.status:
            case SeasonalTopicDraftStatus.DRAFT:
                return next_ == SeasonalTopicDraftStatus.CLOSED
            case SeasonalTopicDraftStatus.PENDING:
                match next_:
                    case SeasonalTopicDraftStatus.ACTIVE:
                        return True
                return False
            case SeasonalTopicDraftStatus.ACTIVE:
                match next_:
                    case SeasonalTopicDraftStatus.SUSPENDED:
                        return True
                return False
            case SeasonalTopicDraftStatus.SUSPENDED:
                match next_:
                    case SeasonalTopicDraftStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalTopicDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal topic draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> SeasonalTopicDraft:
        return SeasonalTopicDraft(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            channel=self.channel,
            created_at=self.created_at,
            contact_email=self.contact_email,
            model_id=self.model_id,
            column=self.column,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_topic_draft(code: str, label: str) -> SeasonalTopicDraft:
    """Starts a seasonal topic draft in status draft."""
    return SeasonalTopicDraft(
        code=code,
        label=label,
        external_ref="",
        channel="",
        created_at=0,
        contact_email="",
        model_id="",
        column="",
        category="",
        status=SeasonalTopicDraftStatus.DRAFT,
    )


class SeasonalTopicDraftRule(Protocol):
    """A rule a seasonal topic draft must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTopicDraft) -> list[str]: ...


@dataclass
class SeasonalTopicDraftExternalRefLengthRule:
    max_length: int

    def check(self, item: SeasonalTopicDraft) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTopicDraftCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalTopicDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalTopicDraftAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: SeasonalTopicDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is unknown"]
        return []


@dataclass
class SeasonalTopicDraftRequiredChannelRule:
    message: str

    def check(self, item: SeasonalTopicDraft) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTopicDraftChannelLengthRule:
    max_length: int

    def check(self, item: SeasonalTopicDraft) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTopicDraftValidator:
    """Runs every rule of a seasonal topic draft."""

    rules: list[SeasonalTopicDraftRule]

    def validate(self, item: SeasonalTopicDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalTopicDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTopicDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_topic_draft_validator() -> SeasonalTopicDraftValidator:
    return SeasonalTopicDraftValidator(
        rules=[SeasonalTopicDraftExternalRefLengthRule(max_length=64), SeasonalTopicDraftCodePrefixRule(prefix="X"), SeasonalTopicDraftAllowedCategoryRule(allowed=["default"]), SeasonalTopicDraftRequiredChannelRule(message="seasonal topic draft needs this field"), SeasonalTopicDraftChannelLengthRule(max_length=16)],
    )


class SeasonalTopicDraftStore(Protocol):
    """Keeps seasonal topic drafts by code."""

    def find(self, code: str) -> SeasonalTopicDraft | None: ...

    def save(self, item: SeasonalTopicDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalTopicDraft]: ...


@dataclass
class MemorySeasonalTopicDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalTopicDraft]
    order: list[str]

    def find(self, code: str) -> SeasonalTopicDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalTopicDraft) -> None:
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

    def list(self) -> list[SeasonalTopicDraft]:
        out: list[SeasonalTopicDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_topic_draft_store() -> SeasonalTopicDraftStore:
    return MemorySeasonalTopicDraftStore(items={}, order=[])


@dataclass
class CachedSeasonalTopicDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalTopicDraftStore
    entries: dict[str, SeasonalTopicDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalTopicDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalTopicDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalTopicDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalTopicDraft]:
        return self.inner.list()


def new_cached_seasonal_topic_draft_store(
    inner: MemorySeasonalTopicDraftStore,
    ttl: int,
    clock: Clock,
) -> SeasonalTopicDraftStore:
    return CachedSeasonalTopicDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalTopicDraftQuery:
    """Selects seasonal topic drafts. Empty fields match all."""

    channel: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalTopicDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalTopicDraft]) -> list[SeasonalTopicDraft]:
        matched: list[SeasonalTopicDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_topic_drafts(
    store: SeasonalTopicDraftStore,
    query: SeasonalTopicDraftQuery,
) -> list[SeasonalTopicDraft]:
    return query.apply(store.list())


class SeasonalTopicDraftModifier(Protocol):
    """One step of the seasonal topic draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalTopicDraft, value: float) -> float: ...


@dataclass
class TieredSeasonalTopicDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalTopicDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalTopicDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalTopicDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSeasonalTopicDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalTopicDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalTopicDraftCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: SeasonalTopicDraft, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentSeasonalTopicDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalTopicDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelSeasonalTopicDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SeasonalTopicDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalTopicDraftEngine:
    """Runs the seasonal topic draft steps in order and keeps a trace of each."""

    steps: list[SeasonalTopicDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalTopicDraft) -> float:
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

    def evaluate_all(self, items: list[SeasonalTopicDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_topic_draft_engine() -> SeasonalTopicDraftEngine:
    return SeasonalTopicDraftEngine(
        steps=[TieredSeasonalTopicDraftAdjuster(bounds=[1426.0, 8137.0, 8204.0, 9819.0], rates=[1.2, 0.82, 0.81, 0.83]), RoundingSeasonalTopicDraftAdjuster(step=5.0), MinimumSeasonalTopicDraftAdjuster(minimum=1.1), SeasonalTopicDraftCreatedAtOffsetAdjuster(weight=1.74), PercentSeasonalTopicDraftAdjuster(percent=1.6), ChannelSeasonalTopicDraftAdjuster(factors={"retail": 0.98, "online": 0.85})],
        trace=[],
        floor=4.8,
        ceiling=58936.3,
    )


def probe_seasonal_topic_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-topic-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_seasonal_topic_draft(score: float) -> str:
    """Names the band a seasonal topic draft score falls in."""
    if score < 10.2:
        return "elevated"
    if score < 11.6:
        return "watch"
    if score < 48.6:
        return "critical"
    if score < 84.1:
        return "ok"
    return "minimal"


def seasonal_topic_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5378.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5378.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_adaptive_schema_windows_for_draft(items: list[AdaptiveSchemaWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_seasonal_topic_drafts_from_window(items: list[AdaptiveSchemaWindow]) -> list[SeasonalTopicDraft]:
    out: list[SeasonalTopicDraft] = []
    for item in items:
        derived = new_seasonal_topic_draft(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_seasonal_topic_draft(item: SeasonalTopicDraft) -> str:
    return adaptive_schema_window_bucket(item.measured_value())
