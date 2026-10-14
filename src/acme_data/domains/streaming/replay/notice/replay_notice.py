"""Replay notices: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ReplayNoticeStatus(StrEnum):
    """Where a replay notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ReplayNotice:
    """A replay notice as the replay team keeps it."""

    code: str
    name: str
    feature_name: str
    capacity: int
    watermark: int
    contact_email: str
    currency: str
    version: int
    tags: list[str]
    reviewer: str
    title: str
    status: ReplayNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayNoticeStatus) -> bool:
        match self.status:
            case ReplayNoticeStatus.REQUESTED:
                match next_:
                    case ReplayNoticeStatus.EXPIRED:
                        return True
                return False
            case ReplayNoticeStatus.GRANTED:
                match next_:
                    case ReplayNoticeStatus.REVOKED:
                        return True
                return False
            case ReplayNoticeStatus.REVOKED:
                match next_:
                    case ReplayNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.watermark) + float(self.capacity), 2)

    def copy(self) -> ReplayNotice:
        return ReplayNotice(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            capacity=self.capacity,
            watermark=self.watermark,
            contact_email=self.contact_email,
            currency=self.currency,
            version=self.version,
            tags=self.tags,
            reviewer=self.reviewer,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_replay_notice(code: str, name: str) -> ReplayNotice:
    """Starts a replay notice in status requested."""
    return ReplayNotice(
        code=code,
        name=name,
        feature_name="",
        capacity=0,
        watermark=0,
        contact_email="",
        currency="",
        version=0,
        tags=[],
        reviewer="",
        title="",
        status=ReplayNoticeStatus.REQUESTED,
    )


class ReplayNoticeRule(Protocol):
    """A rule a replay notice must pass. Check returns its problems, or none."""

    def check(self, item: ReplayNotice) -> list[str]: ...


@dataclass
class ReplayNoticeFeatureNameLengthRule:
    max_length: int

    def check(self, item: ReplayNotice) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayNoticeWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ReplayNotice) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayNoticeCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ReplayNotice) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayNoticeCodeLengthRule:
    max_length: int

    def check(self, item: ReplayNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayNoticeRequiredCodeRule:
    message: str

    def check(self, item: ReplayNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayNoticeRequiredContactEmailRule:
    message: str

    def check(self, item: ReplayNotice) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayNoticeValidator:
    """Runs every rule of a replay notice."""

    rules: list[ReplayNoticeRule]

    def validate(self, item: ReplayNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_notice_validator() -> ReplayNoticeValidator:
    return ReplayNoticeValidator(
        rules=[ReplayNoticeFeatureNameLengthRule(max_length=64), ReplayNoticeWatermarkRangeRule(min=16, max=32), ReplayNoticeCapacityRangeRule(min=1000, max=86400), ReplayNoticeCodeLengthRule(max_length=255), ReplayNoticeRequiredCodeRule(message="replay notice needs a value"), ReplayNoticeRequiredContactEmailRule(message="replay notice needs this field")],
    )


class ReplayNoticeStore(Protocol):
    """Keeps replay notices by code."""

    def find(self, code: str) -> ReplayNotice | None: ...

    def save(self, item: ReplayNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayNotice]: ...


@dataclass
class MemoryReplayNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayNotice]
    order: list[str]

    def find(self, code: str) -> ReplayNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayNotice) -> None:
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

    def list(self) -> list[ReplayNotice]:
        out: list[ReplayNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_notice_store() -> ReplayNoticeStore:
    return MemoryReplayNoticeStore(items={}, order=[])


@dataclass
class CachedReplayNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayNoticeStore
    entries: dict[str, ReplayNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayNotice]:
        return self.inner.list()


def new_cached_replay_notice_store(inner: MemoryReplayNoticeStore, ttl: int, clock: Clock) -> ReplayNoticeStore:
    return CachedReplayNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayNoticeQuery:
    """Selects replay notices. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayNotice]) -> list[ReplayNotice]:
        matched: list[ReplayNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_notices(store: ReplayNoticeStore, query: ReplayNoticeQuery) -> list[ReplayNotice]:
    return query.apply(store.list())


class ReplayNoticeFactor(Protocol):
    """One step of the replay notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayNotice, value: float) -> float: ...


@dataclass
class CapReplayNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ReplayNoticeWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ReplayNotice, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class RoundingReplayNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumReplayNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentReplayNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameReplayNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ReplayNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ReplayNoticeEngine:
    """Runs the replay notice steps in order and keeps a trace of each."""

    steps: list[ReplayNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayNotice) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ReplayNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_notice_engine() -> ReplayNoticeEngine:
    return ReplayNoticeEngine(
        steps=[CapReplayNoticeAdjuster(cap=3798.0), ReplayNoticeWatermarkOffsetAdjuster(weight=0.03), RoundingReplayNoticeAdjuster(step=5.0), MinimumReplayNoticeAdjuster(minimum=38.5), PercentReplayNoticeAdjuster(percent=-8.3), NameReplayNoticeAdjuster(factors={"east": 0.73, "online": 0.76})],
        trace=[],
        floor=2.7,
        ceiling=84614.7,
    )


@dataclass
class ReplayNoticeView:
    """How screens and exports show a replay notice."""

    code_text: str
    name: str
    feature_name: str
    capacity_text: str
    watermark: str
    contact_email_text: str
    currency_text: str
    version: str
    reviewer: str
    title: str
    status_label: str


def to_replay_notice_view(item: ReplayNotice) -> ReplayNoticeView:
    return ReplayNoticeView(
        code_text=item.code,
        name=item.name,
        feature_name=item.feature_name,
        capacity_text=str(item.capacity),
        watermark=str(item.watermark),
        contact_email_text=truncate(item.contact_email, 64),
        currency_text=item.currency,
        version=str(item.version),
        reviewer=truncate(item.reviewer, 120),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_replay_notice_views(items: list[ReplayNotice]) -> list[ReplayNoticeView]:
    views: list[ReplayNoticeView] = []
    for item in items:
        views.append(to_replay_notice_view(item))
    return views


def sum_replay_notice_view(view: ReplayNoticeView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_watermark = int(view.watermark)
    parsed_version = int(view.version)
    return float(parsed_capacity) + float(parsed_watermark) + float(parsed_version)


def probe_replay_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def replay_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
