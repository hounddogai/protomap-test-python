"""Rule set checkpoints: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RuleSetCheckpointStatus(StrEnum):
    """Where a rule set checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RuleSetCheckpoint:
    """The record of a rule set checkpoint and its current status."""

    code: str
    name: str
    timezone: str
    updated_at: int
    reviewer: str
    locale: str
    watermark: int
    column: str
    limit: int
    status: RuleSetCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetCheckpointStatus) -> bool:
        match self.status:
            case RuleSetCheckpointStatus.REQUESTED:
                match next_:
                    case RuleSetCheckpointStatus.REVOKED:
                        return True
                return False
            case RuleSetCheckpointStatus.GRANTED:
                match next_:
                    case RuleSetCheckpointStatus.REVOKED | RuleSetCheckpointStatus.EXPIRED:
                        return True
                return False
            case RuleSetCheckpointStatus.REVOKED:
                return next_ == RuleSetCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: RuleSetCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'rule set checkpoint'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.updated_at) - float(self.limit), 2)

    def copy(self) -> RuleSetCheckpoint:
        return RuleSetCheckpoint(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            updated_at=self.updated_at,
            reviewer=self.reviewer,
            locale=self.locale,
            watermark=self.watermark,
            column=self.column,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rule_set_checkpoint(code: str, name: str) -> RuleSetCheckpoint:
    """Starts a rule set checkpoint in status requested."""
    return RuleSetCheckpoint(
        code=code,
        name=name,
        timezone="",
        updated_at=0,
        reviewer="",
        locale="",
        watermark=0,
        column="",
        limit=0,
        status=RuleSetCheckpointStatus.REQUESTED,
    )


class RuleSetCheckpointRule(Protocol):
    """A rule a rule set checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetCheckpoint) -> list[str]: ...


@dataclass
class RuleSetCheckpointWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetCheckpoint) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetCheckpointNameLengthRule:
    max_length: int

    def check(self, item: RuleSetCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetCheckpointRequiredNameRule:
    message: str

    def check(self, item: RuleSetCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetCheckpointUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetCheckpoint) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RuleSetCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetCheckpointReviewerLengthRule:
    max_length: int

    def check(self, item: RuleSetCheckpoint) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetCheckpointValidator:
    """Runs every rule of a rule set checkpoint."""

    rules: list[RuleSetCheckpointRule]

    def validate(self, item: RuleSetCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_checkpoint_validator() -> RuleSetCheckpointValidator:
    return RuleSetCheckpointValidator(
        rules=[RuleSetCheckpointWatermarkRangeRule(min=64, max=80), RuleSetCheckpointNameLengthRule(max_length=32), RuleSetCheckpointRequiredNameRule(message="rule set checkpoint needs this field"), RuleSetCheckpointUpdatedAtRangeRule(min=80, max=86400), RuleSetCheckpointCodePrefixRule(prefix="X"), RuleSetCheckpointReviewerLengthRule(max_length=1000)],
    )


class RuleSetCheckpointStore(Protocol):
    """Keeps rule set checkpoints by code."""

    def find(self, code: str) -> RuleSetCheckpoint | None: ...

    def save(self, item: RuleSetCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetCheckpoint]: ...


@dataclass
class MemoryRuleSetCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetCheckpoint]
    order: list[str]

    def find(self, code: str) -> RuleSetCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetCheckpoint) -> None:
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

    def list(self) -> list[RuleSetCheckpoint]:
        out: list[RuleSetCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_checkpoint_store() -> RuleSetCheckpointStore:
    return MemoryRuleSetCheckpointStore(items={}, order=[])


@dataclass
class CachedRuleSetCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetCheckpointStore
    entries: dict[str, RuleSetCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetCheckpoint]:
        return self.inner.list()


def new_cached_rule_set_checkpoint_store(
    inner: MemoryRuleSetCheckpointStore,
    ttl: int,
    clock: Clock,
) -> RuleSetCheckpointStore:
    return CachedRuleSetCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetCheckpointQuery:
    """Selects rule set checkpoints. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetCheckpoint]) -> list[RuleSetCheckpoint]:
        matched: list[RuleSetCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_checkpoints(
    store: RuleSetCheckpointStore,
    query: RuleSetCheckpointQuery,
) -> list[RuleSetCheckpoint]:
    return query.apply(store.list())


class RuleSetCheckpointFactor(Protocol):
    """One step of the rule set checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetCheckpoint, value: float) -> float: ...


@dataclass
class TieredRuleSetCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleRuleSetCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RuleSetCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRuleSetCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRuleSetCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRuleSetCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetCheckpointEngine:
    """Runs the rule set checkpoint steps in order and keeps a trace of each."""

    steps: list[RuleSetCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetCheckpoint) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_checkpoint_engine(flags: Registry) -> RuleSetCheckpointEngine:
    return RuleSetCheckpointEngine(
        steps=[TieredRuleSetCheckpointAdjuster(bounds=[5505.0, 9472.0], rates=[0.85, 0.85]), LocaleRuleSetCheckpointAdjuster(factors={"south": 1.23, "west": 1.23}), MinimumRuleSetCheckpointAdjuster(minimum=19.9), FlaggedRuleSetCheckpointAdjuster(flags=flags, flag="rule-set-checkpoint-scheduled", percent=-7.3), PercentRuleSetCheckpointAdjuster(percent=-5.4)],
        trace=[],
        floor=3.9,
        ceiling=36630.8,
    )


@dataclass
class RuleSetCheckpointView:
    """How screens and exports show a rule set checkpoint."""

    code: str
    name_text: str
    timezone: str
    updated_at_text: str
    reviewer: str
    locale_text: str
    watermark: str
    column: str
    limit_text: str
    status_label: str


def to_rule_set_checkpoint_view(item: RuleSetCheckpoint) -> RuleSetCheckpointView:
    return RuleSetCheckpointView(
        code=truncate(item.code, 64),
        name_text=item.name,
        timezone=item.timezone,
        updated_at_text=str(item.updated_at),
        reviewer=item.reviewer,
        locale_text=item.locale,
        watermark=str(item.watermark),
        column=item.column,
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_checkpoint_views(items: list[RuleSetCheckpoint]) -> list[RuleSetCheckpointView]:
    views: list[RuleSetCheckpointView] = []
    for item in items:
        views.append(to_rule_set_checkpoint_view(item))
    return views


def sum_rule_set_checkpoint_view(view: RuleSetCheckpointView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_watermark = int(view.watermark)
    parsed_limit = int(view.limit_text)
    return float(parsed_updated_at) + float(parsed_watermark) + float(parsed_limit)


def rule_set_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_rule_set_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_rule_set_checkpoint(score: float) -> str:
    """Names the band a rule set checkpoint score falls in."""
    if score < 31.1:
        return "ok"
    if score < 46.3:
        return "minimal"
    if score < 59.7:
        return "high"
    return "critical"


def normalize_rule_set_checkpoint_code(code: str) -> str:
    """Puts a rule set checkpoint code in its canonical RSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSC-"):
        return clean
    return f"RSC-{clean.replace(' ', '-')}"
