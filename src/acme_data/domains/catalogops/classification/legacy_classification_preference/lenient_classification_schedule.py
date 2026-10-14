"""Lenient classification schedules: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LenientClassificationScheduleStatus(StrEnum):
    """Where a lenient classification schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientClassificationSchedule:
    """One lenient classification schedule, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    ratio: float
    watermark: int
    rate: float
    accuracy: float
    expires_at: int
    region: str
    status: LenientClassificationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientClassificationScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientClassificationScheduleStatus) -> bool:
        match self.status:
            case LenientClassificationScheduleStatus.REQUESTED:
                match next_:
                    case LenientClassificationScheduleStatus.GRANTED | LenientClassificationScheduleStatus.REVOKED:
                        return True
                return False
            case LenientClassificationScheduleStatus.GRANTED:
                return next_ == LenientClassificationScheduleStatus.REVOKED
            case LenientClassificationScheduleStatus.REVOKED:
                match next_:
                    case LenientClassificationScheduleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientClassificationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient classification schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(float(self.watermark) * self.rate, 2)

    def copy(self) -> LenientClassificationSchedule:
        return LenientClassificationSchedule(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            ratio=self.ratio,
            watermark=self.watermark,
            rate=self.rate,
            accuracy=self.accuracy,
            expires_at=self.expires_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_classification_schedule(code: str, name: str) -> LenientClassificationSchedule:
    """Starts a lenient classification schedule in status requested."""
    return LenientClassificationSchedule(
        code=code,
        name=name,
        model_id="",
        ratio=0.0,
        watermark=0,
        rate=0.0,
        accuracy=0.0,
        expires_at=0,
        region="",
        status=LenientClassificationScheduleStatus.REQUESTED,
    )


class LenientClassificationScheduleRule(Protocol):
    """A rule a lenient classification schedule must pass. Check returns its problems, or none."""

    def check(self, item: LenientClassificationSchedule) -> list[str]: ...


@dataclass
class LenientClassificationScheduleRegionLengthRule:
    max_length: int

    def check(self, item: LenientClassificationSchedule) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientClassificationScheduleModelIdLengthRule:
    max_length: int

    def check(self, item: LenientClassificationSchedule) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientClassificationScheduleRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientClassificationSchedule) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class LenientClassificationScheduleValidator:
    """Runs every rule of a lenient classification schedule."""

    rules: list[LenientClassificationScheduleRule]

    def validate(self, item: LenientClassificationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientClassificationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientClassificationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_classification_schedule_validator() -> LenientClassificationScheduleValidator:
    return LenientClassificationScheduleValidator(
        rules=[LenientClassificationScheduleRegionLengthRule(max_length=1000), LenientClassificationScheduleModelIdLengthRule(max_length=86400), LenientClassificationScheduleRatioRangeRule(min=8.7, max=1731.4)],
    )


class LenientClassificationScheduleStore(Protocol):
    """Keeps lenient classification schedules by code."""

    def find(self, code: str) -> LenientClassificationSchedule | None: ...

    def save(self, item: LenientClassificationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientClassificationSchedule]: ...


@dataclass
class MemoryLenientClassificationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientClassificationSchedule]
    order: list[str]

    def find(self, code: str) -> LenientClassificationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientClassificationSchedule) -> None:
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

    def list(self) -> list[LenientClassificationSchedule]:
        out: list[LenientClassificationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_classification_schedule_store() -> LenientClassificationScheduleStore:
    return MemoryLenientClassificationScheduleStore(items={}, order=[])


@dataclass
class CachedLenientClassificationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientClassificationScheduleStore
    entries: dict[str, LenientClassificationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientClassificationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientClassificationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientClassificationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientClassificationSchedule]:
        return self.inner.list()


def new_cached_lenient_classification_schedule_store(
    inner: MemoryLenientClassificationScheduleStore,
    ttl: int,
    clock: Clock,
) -> LenientClassificationScheduleStore:
    return CachedLenientClassificationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientClassificationScheduleQuery:
    """Selects lenient classification schedules. Empty fields match all."""

    region: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientClassificationSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientClassificationSchedule]) -> list[LenientClassificationSchedule]:
        matched: list[LenientClassificationSchedule] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_classification_schedules(
    store: LenientClassificationScheduleStore,
    query: LenientClassificationScheduleQuery,
) -> list[LenientClassificationSchedule]:
    return query.apply(store.list())


class LenientClassificationScheduleModifier(Protocol):
    """One step of the lenient classification schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientClassificationSchedule, value: float) -> float: ...


@dataclass
class RoundingLenientClassificationScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientClassificationSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLenientClassificationScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientClassificationSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientClassificationScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientClassificationSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientClassificationScheduleEngine:
    """Runs the lenient classification schedule steps in order and keeps a trace of each."""

    steps: list[LenientClassificationScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientClassificationSchedule) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientClassificationSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_classification_schedule_engine(flags: Registry) -> LenientClassificationScheduleEngine:
    return LenientClassificationScheduleEngine(
        steps=[RoundingLenientClassificationScheduleAdjuster(step=0.25), FlaggedLenientClassificationScheduleAdjuster(flags=flags, flag="lenient-classification-schedule-pending", percent=3.5), MinimumLenientClassificationScheduleAdjuster(minimum=1.8)],
        trace=[],
        floor=2.5,
        ceiling=16415.9,
    )


@dataclass
class LenientClassificationScheduleView:
    """How screens and exports show a lenient classification schedule."""

    code_text: str
    name: str
    model_id: str
    ratio_text: str
    watermark_text: str
    rate: str
    accuracy: str
    expires_at: str
    region: str
    status_label: str


def to_lenient_classification_schedule_view(
    item: LenientClassificationSchedule,
) -> LenientClassificationScheduleView:
    return LenientClassificationScheduleView(
        code_text=item.code,
        name=item.name,
        model_id=item.model_id,
        ratio_text=format(item.ratio, ".2f"),
        watermark_text=str(item.watermark),
        rate=format(item.rate, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        expires_at=str(item.expires_at),
        region=truncate(item.region, 40),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_classification_schedule_views(
    items: list[LenientClassificationSchedule],
) -> list[LenientClassificationScheduleView]:
    views: list[LenientClassificationScheduleView] = []
    for item in items:
        views.append(to_lenient_classification_schedule_view(item))
    return views


def sum_lenient_classification_schedule_view(view: LenientClassificationScheduleView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_watermark = int(view.watermark_text)
    parsed_rate = float(view.rate)
    return parsed_ratio + float(parsed_watermark) + parsed_rate


@dataclass
class LenientClassificationScheduleCoordinator:
    """Moves lenient classification schedules through their life cycle and keeps a journal of what it did."""

    store: LenientClassificationScheduleStore
    validator: LenientClassificationScheduleValidator
    clock: Clock
    journal: list[str]
    engine: LenientClassificationScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient classification schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientClassificationScheduleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient classification schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientClassificationScheduleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient classification schedule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_classification_schedule_coordinator(
    store: LenientClassificationScheduleStore,
    clock: Clock,
    flags: Registry,
) -> LenientClassificationScheduleCoordinator:
    return LenientClassificationScheduleCoordinator(
        store=store,
        validator=default_lenient_classification_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_classification_schedule_engine(flags),
    )


def lenient_classification_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_classification_schedule(score: float) -> str:
    """Names the band a lenient classification schedule score falls in."""
    if score < 14.8:
        return "medium"
    if score < 48.9:
        return "elevated"
    return "critical"


def lenient_classification_schedule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_lenient_classification_schedule_code(code: str) -> str:
    """Puts a lenient classification schedule code in its canonical LCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCS-"):
        return clean
    return f"LCS-{clean.replace(' ', '-')}"
