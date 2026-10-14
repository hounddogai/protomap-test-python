"""Fallback access request preferences: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.entry.access_request_preference import (
    AccessRequestPreference,
    classify_access_request_preference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackAccessRequestPreferenceStatus(StrEnum):
    """Where a fallback access request preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackAccessRequestPreference:
    """One fallback access request preference, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    created_at: int
    row_count: int
    ceiling: float
    revision: int
    approved: bool
    channel: str
    job_id: str
    status: FallbackAccessRequestPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestPreferenceStatus) -> bool:
        match self.status:
            case FallbackAccessRequestPreferenceStatus.IDLE:
                return next_ == FallbackAccessRequestPreferenceStatus.DRAINING
            case FallbackAccessRequestPreferenceStatus.WARMING:
                return next_ == FallbackAccessRequestPreferenceStatus.READY or next_ == FallbackAccessRequestPreferenceStatus.DRAINING
            case FallbackAccessRequestPreferenceStatus.READY:
                match next_:
                    case FallbackAccessRequestPreferenceStatus.STOPPED:
                        return True
                return False
            case FallbackAccessRequestPreferenceStatus.DRAINING:
                return next_ == FallbackAccessRequestPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: FallbackAccessRequestPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(float(self.created_at) * self.ceiling, 2)

    def copy(self) -> FallbackAccessRequestPreference:
        return FallbackAccessRequestPreference(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            created_at=self.created_at,
            row_count=self.row_count,
            ceiling=self.ceiling,
            revision=self.revision,
            approved=self.approved,
            channel=self.channel,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_access_request_preference(code: str, title: str) -> FallbackAccessRequestPreference:
    """Starts a fallback access request preference in status idle."""
    return FallbackAccessRequestPreference(
        code=code,
        title=title,
        watermark=0,
        created_at=0,
        row_count=0,
        ceiling=0.0,
        revision=0,
        approved=False,
        channel="",
        job_id="",
        status=FallbackAccessRequestPreferenceStatus.IDLE,
    )


class FallbackAccessRequestPreferenceRule(Protocol):
    """A rule a fallback access request preference must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAccessRequestPreference) -> list[str]: ...


@dataclass
class FallbackAccessRequestPreferenceRequiredTitleRule:
    message: str

    def check(self, item: FallbackAccessRequestPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAccessRequestPreferenceRequiredChannelRule:
    message: str

    def check(self, item: FallbackAccessRequestPreference) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAccessRequestPreferenceWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAccessRequestPreference) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAccessRequestPreferenceJobIdLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestPreference) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestPreferenceCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAccessRequestPreference) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class FallbackAccessRequestPreferenceValidator:
    """Runs every rule of a fallback access request preference."""

    rules: list[FallbackAccessRequestPreferenceRule]

    def validate(self, item: FallbackAccessRequestPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackAccessRequestPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAccessRequestPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_access_request_preference_validator() -> FallbackAccessRequestPreferenceValidator:
    return FallbackAccessRequestPreferenceValidator(
        rules=[FallbackAccessRequestPreferenceRequiredTitleRule(message="fallback access request preference needs this field"), FallbackAccessRequestPreferenceRequiredChannelRule(message="fallback access request preference needs a value"), FallbackAccessRequestPreferenceWatermarkRangeRule(min=16, max=86400), FallbackAccessRequestPreferenceJobIdLengthRule(max_length=255), FallbackAccessRequestPreferenceCodeLengthRule(max_length=86400), FallbackAccessRequestPreferenceCreatedAtRangeRule(min=64, max=86400)],
    )


class FallbackAccessRequestPreferenceStore(Protocol):
    """Keeps fallback access request preferences by code."""

    def find(self, code: str) -> FallbackAccessRequestPreference | None: ...

    def save(self, item: FallbackAccessRequestPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAccessRequestPreference]: ...


@dataclass
class MemoryFallbackAccessRequestPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAccessRequestPreference]
    order: list[str]

    def find(self, code: str) -> FallbackAccessRequestPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAccessRequestPreference) -> None:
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

    def list(self) -> list[FallbackAccessRequestPreference]:
        out: list[FallbackAccessRequestPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_access_request_preference_store() -> FallbackAccessRequestPreferenceStore:
    return MemoryFallbackAccessRequestPreferenceStore(items={}, order=[])


@dataclass
class CachedFallbackAccessRequestPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAccessRequestPreferenceStore
    entries: dict[str, FallbackAccessRequestPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAccessRequestPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAccessRequestPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAccessRequestPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAccessRequestPreference]:
        return self.inner.list()


def new_cached_fallback_access_request_preference_store(
    inner: MemoryFallbackAccessRequestPreferenceStore,
    ttl: int,
    clock: Clock,
) -> FallbackAccessRequestPreferenceStore:
    return CachedFallbackAccessRequestPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAccessRequestPreferenceQuery:
    """Selects fallback access request preferences. Empty fields match all."""

    channel: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAccessRequestPreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAccessRequestPreference]) -> list[FallbackAccessRequestPreference]:
        matched: list[FallbackAccessRequestPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_access_request_preferences(
    store: FallbackAccessRequestPreferenceStore,
    query: FallbackAccessRequestPreferenceQuery,
) -> list[FallbackAccessRequestPreference]:
    return query.apply(store.list())


class FallbackAccessRequestPreferenceStep(Protocol):
    """One step of the fallback access request preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackAccessRequestPreference, value: float) -> float: ...


@dataclass
class CapFallbackAccessRequestPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackAccessRequestPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackAccessRequestPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackAccessRequestPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelFallbackAccessRequestPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: FallbackAccessRequestPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackAccessRequestPreferenceRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: FallbackAccessRequestPreference, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class MinimumFallbackAccessRequestPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackAccessRequestPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackAccessRequestPreferenceEngine:
    """Runs the fallback access request preference steps in order and keeps a trace of each."""

    steps: list[FallbackAccessRequestPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackAccessRequestPreference) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackAccessRequestPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_access_request_preference_engine(flags: Registry) -> FallbackAccessRequestPreferenceEngine:
    return FallbackAccessRequestPreferenceEngine(
        steps=[CapFallbackAccessRequestPreferenceAdjuster(cap=634.0), FlaggedFallbackAccessRequestPreferenceAdjuster(flags=flags, flag="fallback-access-request-preference-capped", percent=-8.9), ChannelFallbackAccessRequestPreferenceAdjuster(factors={"east": 0.88, "retail": 1.38, "west": 0.77}), FallbackAccessRequestPreferenceRevisionOffsetAdjuster(weight=1.25), MinimumFallbackAccessRequestPreferenceAdjuster(minimum=49.8)],
        trace=[],
        floor=0.2,
        ceiling=51500.1,
    )


@dataclass
class FallbackAccessRequestPreferenceView:
    """How screens and exports show a fallback access request preference."""

    code: str
    title: str
    watermark: str
    created_at: str
    row_count: str
    ceiling: str
    revision_text: str
    approved: str
    channel: str
    job_id_text: str
    status_label: str


def to_fallback_access_request_preference_view(
    item: FallbackAccessRequestPreference,
) -> FallbackAccessRequestPreferenceView:
    return FallbackAccessRequestPreferenceView(
        code=item.code,
        title=item.title,
        watermark=str(item.watermark),
        created_at=str(item.created_at),
        row_count=str(item.row_count),
        ceiling=format(item.ceiling, ".2f"),
        revision_text=str(item.revision),
        approved=f"{item.approved}",
        channel=item.channel,
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_access_request_preference_views(
    items: list[FallbackAccessRequestPreference],
) -> list[FallbackAccessRequestPreferenceView]:
    views: list[FallbackAccessRequestPreferenceView] = []
    for item in items:
        views.append(to_fallback_access_request_preference_view(item))
    return views


def sum_fallback_access_request_preference_view(view: FallbackAccessRequestPreferenceView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_created_at = int(view.created_at)
    parsed_row_count = int(view.row_count)
    return float(parsed_watermark) + float(parsed_created_at) + float(parsed_row_count)


@dataclass
class FallbackAccessRequestPreferenceCoordinator:
    """Moves fallback access request preferences through their life cycle and keeps a journal of what it did."""

    store: FallbackAccessRequestPreferenceStore
    validator: FallbackAccessRequestPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: FallbackAccessRequestPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAccessRequestPreferenceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAccessRequestPreferenceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request preference {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_access_request_preference_coordinator(
    store: FallbackAccessRequestPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> FallbackAccessRequestPreferenceCoordinator:
    return FallbackAccessRequestPreferenceCoordinator(
        store=store,
        validator=default_fallback_access_request_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_access_request_preference_engine(flags),
    )


def fallback_access_request_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_fallback_access_request_preference(score: float) -> str:
    """Names the band a fallback access request preference score falls in."""
    if score < 60.8:
        return "critical"
    if score < 80.9:
        return "high"
    return "ok"


def summarize_access_request_preferences_for_preference(items: list[AccessRequestPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_fallback_access_request_preferences_from_preference(
    items: list[AccessRequestPreference],
) -> list[FallbackAccessRequestPreference]:
    out: list[FallbackAccessRequestPreference] = []
    for item in items:
        derived = new_fallback_access_request_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_fallback_access_request_preference(item: FallbackAccessRequestPreference) -> str:
    return classify_access_request_preference(item.projected_total())
