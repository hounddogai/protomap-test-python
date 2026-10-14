"""Default schema tiers: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.review.regional_replay_bundle import (
    RegionalReplayBundle,
    regional_replay_bundle_weight,
)
from acme_data.domains.streaming.schema.window.adaptive_schema_schedule import (
    AdaptiveSchemaSchedule,
    normalize_adaptive_schema_schedule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultSchemaTierStatus(StrEnum):
    """Where a default schema tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultSchemaTier:
    """A default schema tier as the schema team keeps it."""

    code: str
    name: str
    timezone: str
    region: str
    sample_rate: float
    bytes_scanned: int
    score: float
    visible: bool
    contact_email: str
    threshold: float
    watermark: int
    status: DefaultSchemaTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSchemaTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultSchemaTierStatus) -> bool:
        match self.status:
            case DefaultSchemaTierStatus.OPEN:
                return next_ == DefaultSchemaTierStatus.RESOLVED
            case DefaultSchemaTierStatus.IN_REVIEW:
                return next_ == DefaultSchemaTierStatus.RESOLVED
            case DefaultSchemaTierStatus.RESOLVED:
                return next_ == DefaultSchemaTierStatus.REOPENED or next_ == DefaultSchemaTierStatus.ARCHIVED
            case DefaultSchemaTierStatus.REOPENED:
                return next_ == DefaultSchemaTierStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultSchemaTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schema tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_load(self) -> float:
        return round(float(self.bytes_scanned) - self.threshold, 2)

    def copy(self) -> DefaultSchemaTier:
        return DefaultSchemaTier(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            region=self.region,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            score=self.score,
            visible=self.visible,
            contact_email=self.contact_email,
            threshold=self.threshold,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_schema_tier(code: str, name: str) -> DefaultSchemaTier:
    """Starts a default schema tier in status open."""
    return DefaultSchemaTier(
        code=code,
        name=name,
        timezone="",
        region="",
        sample_rate=0.0,
        bytes_scanned=0,
        score=0.0,
        visible=False,
        contact_email="",
        threshold=0.0,
        watermark=0,
        status=DefaultSchemaTierStatus.OPEN,
    )


class DefaultSchemaTierRule(Protocol):
    """A rule a default schema tier must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSchemaTier) -> list[str]: ...


@dataclass
class DefaultSchemaTierCodePrefixRule:
    prefix: str

    def check(self, item: DefaultSchemaTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultSchemaTierTimezoneLengthRule:
    max_length: int

    def check(self, item: DefaultSchemaTier) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSchemaTierCodeLengthRule:
    max_length: int

    def check(self, item: DefaultSchemaTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSchemaTierSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: DefaultSchemaTier) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class DefaultSchemaTierValidator:
    """Runs every rule of a default schema tier."""

    rules: list[DefaultSchemaTierRule]

    def validate(self, item: DefaultSchemaTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSchemaTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSchemaTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_schema_tier_validator() -> DefaultSchemaTierValidator:
    return DefaultSchemaTierValidator(
        rules=[DefaultSchemaTierCodePrefixRule(prefix="ACM"), DefaultSchemaTierTimezoneLengthRule(max_length=32), DefaultSchemaTierCodeLengthRule(max_length=1000), DefaultSchemaTierSampleRateRangeRule(min=0.8, max=2898.6)],
    )


class DefaultSchemaTierStore(Protocol):
    """Keeps default schema tiers by code."""

    def find(self, code: str) -> DefaultSchemaTier | None: ...

    def save(self, item: DefaultSchemaTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSchemaTier]: ...


@dataclass
class MemoryDefaultSchemaTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSchemaTier]
    order: list[str]

    def find(self, code: str) -> DefaultSchemaTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSchemaTier) -> None:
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

    def list(self) -> list[DefaultSchemaTier]:
        out: list[DefaultSchemaTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_schema_tier_store() -> DefaultSchemaTierStore:
    return MemoryDefaultSchemaTierStore(items={}, order=[])


@dataclass
class CachedDefaultSchemaTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSchemaTierStore
    entries: dict[str, DefaultSchemaTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSchemaTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSchemaTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSchemaTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSchemaTier]:
        return self.inner.list()


def new_cached_default_schema_tier_store(
    inner: MemoryDefaultSchemaTierStore,
    ttl: int,
    clock: Clock,
) -> DefaultSchemaTierStore:
    return CachedDefaultSchemaTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DefaultSchemaTierQuery:
    """Selects default schema tiers. Empty fields match all."""

    region: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSchemaTier) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSchemaTier]) -> list[DefaultSchemaTier]:
        matched: list[DefaultSchemaTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_schema_tiers(
    store: DefaultSchemaTierStore,
    query: DefaultSchemaTierQuery,
) -> list[DefaultSchemaTier]:
    return query.apply(store.list())


class DefaultSchemaTierAdjuster(Protocol):
    """One step of the default schema tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSchemaTier, value: float) -> float: ...


@dataclass
class FlaggedDefaultSchemaTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultSchemaTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultSchemaTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSchemaTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultSchemaTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultSchemaTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultSchemaTierEngine:
    """Runs the default schema tier steps in order and keeps a trace of each."""

    steps: list[DefaultSchemaTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultSchemaTier) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[DefaultSchemaTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_schema_tier_engine(flags: Registry) -> DefaultSchemaTierEngine:
    return DefaultSchemaTierEngine(
        steps=[FlaggedDefaultSchemaTierAdjuster(flags=flags, flag="default-schema-tier-strict", percent=3.9), CapDefaultSchemaTierAdjuster(cap=847.0), RoundingDefaultSchemaTierAdjuster(step=0.5)],
        trace=[],
        floor=1.7,
        ceiling=78114.4,
    )


@dataclass
class DefaultSchemaTierView:
    """How screens and exports show a default schema tier."""

    code: str
    name: str
    timezone_text: str
    region: str
    sample_rate_text: str
    bytes_scanned_text: str
    score: str
    visible: str
    contact_email: str
    threshold_text: str
    watermark: str
    status_label: str


def to_default_schema_tier_view(item: DefaultSchemaTier) -> DefaultSchemaTierView:
    return DefaultSchemaTierView(
        code=item.code,
        name=item.name,
        timezone_text=truncate(item.timezone, 64),
        region=item.region,
        sample_rate_text=format(item.sample_rate, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        score=format(item.score, ".2f"),
        visible=f"{item.visible}",
        contact_email=truncate(item.contact_email, 120),
        threshold_text=format(item.threshold, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_default_schema_tier_views(items: list[DefaultSchemaTier]) -> list[DefaultSchemaTierView]:
    views: list[DefaultSchemaTierView] = []
    for item in items:
        views.append(to_default_schema_tier_view(item))
    return views


def sum_default_schema_tier_view(view: DefaultSchemaTierView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_score = float(view.score)
    return parsed_sample_rate + float(parsed_bytes_scanned) + parsed_score


@dataclass
class DefaultSchemaTierCoordinator:
    """Moves default schema tiers through their life cycle and keeps a journal of what it did."""

    store: DefaultSchemaTierStore
    validator: DefaultSchemaTierValidator
    clock: Clock
    journal: list[str]
    engine: DefaultSchemaTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSchemaTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSchemaTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema tier {code} not found")
        result = self.engine.price(item)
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


def new_default_schema_tier_coordinator(
    store: DefaultSchemaTierStore,
    clock: Clock,
    flags: Registry,
) -> DefaultSchemaTierCoordinator:
    return DefaultSchemaTierCoordinator(
        store=store,
        validator=default_default_schema_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_default_schema_tier_engine(flags),
    )


def classify_default_schema_tier(score: float) -> str:
    """Names the band a default schema tier score falls in."""
    if score < 72.8:
        return "ok"
    if score < 88.4:
        return "medium"
    return "low"


def default_schema_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_schema_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-schema-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_schema_schedules_for_tier(items: list[AdaptiveSchemaSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_default_schema_tiers_from_schedule(items: list[AdaptiveSchemaSchedule]) -> list[DefaultSchemaTier]:
    out: list[DefaultSchemaTier] = []
    for item in items:
        derived = new_default_schema_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_default_schema_tier(item: DefaultSchemaTier) -> str:
    return normalize_adaptive_schema_schedule_code(item.code)


def summarize_regional_replay_bundles_for_tier(items: list[RegionalReplayBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_default_schema_tiers_from_bundle(items: list[RegionalReplayBundle]) -> list[DefaultSchemaTier]:
    out: list[DefaultSchemaTier] = []
    for item in items:
        derived = new_default_schema_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_default_schema_tier(item: DefaultSchemaTier) -> float:
    return regional_replay_bundle_weight(7, True)
