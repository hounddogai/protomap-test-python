"""Scheduled tag policy notices: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.template.manual_steward_mapping import ManualStewardMapping
from acme_data.domains.catalogops.steward.template.strict_steward_adjustment import strict_steward_adjustment_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ScheduledTagPolicyNoticeStatus(StrEnum):
    """Where a scheduled tag policy notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledTagPolicyNotice:
    """The record of a scheduled tag policy notice and its current status."""

    code: str
    title: str
    window_days: int
    row_count: int
    limit: int
    weight: float
    contact_email: str
    accuracy: float
    revision: int
    status: ScheduledTagPolicyNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTagPolicyNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTagPolicyNoticeStatus) -> bool:
        match self.status:
            case ScheduledTagPolicyNoticeStatus.NEW:
                return next_ == ScheduledTagPolicyNoticeStatus.RUNNING or next_ == ScheduledTagPolicyNoticeStatus.FAILED
            case ScheduledTagPolicyNoticeStatus.QUEUED:
                match next_:
                    case ScheduledTagPolicyNoticeStatus.DONE:
                        return True
                return False
            case ScheduledTagPolicyNoticeStatus.RUNNING:
                return next_ == ScheduledTagPolicyNoticeStatus.DONE
            case ScheduledTagPolicyNoticeStatus.DONE:
                match next_:
                    case ScheduledTagPolicyNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledTagPolicyNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled tag policy notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.window_days) * float(self.row_count), 2)

    def copy(self) -> ScheduledTagPolicyNotice:
        return ScheduledTagPolicyNotice(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            row_count=self.row_count,
            limit=self.limit,
            weight=self.weight,
            contact_email=self.contact_email,
            accuracy=self.accuracy,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_tag_policy_notice(code: str, title: str) -> ScheduledTagPolicyNotice:
    """Starts a scheduled tag policy notice in status new."""
    return ScheduledTagPolicyNotice(
        code=code,
        title=title,
        window_days=0,
        row_count=0,
        limit=0,
        weight=0.0,
        contact_email="",
        accuracy=0.0,
        revision=0,
        status=ScheduledTagPolicyNoticeStatus.NEW,
    )


class ScheduledTagPolicyNoticeRule(Protocol):
    """A rule a scheduled tag policy notice must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTagPolicyNotice) -> list[str]: ...


@dataclass
class ScheduledTagPolicyNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledTagPolicyNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledTagPolicyNoticeRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledTagPolicyNotice) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledTagPolicyNoticeContactEmailLengthRule:
    max_length: int

    def check(self, item: ScheduledTagPolicyNotice) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTagPolicyNoticeCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledTagPolicyNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTagPolicyNoticeValidator:
    """Runs every rule of a scheduled tag policy notice."""

    rules: list[ScheduledTagPolicyNoticeRule]

    def validate(self, item: ScheduledTagPolicyNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledTagPolicyNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTagPolicyNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_tag_policy_notice_validator() -> ScheduledTagPolicyNoticeValidator:
    return ScheduledTagPolicyNoticeValidator(
        rules=[ScheduledTagPolicyNoticeCodePrefixRule(prefix="OPS"), ScheduledTagPolicyNoticeRowCountRangeRule(min=3600, max=3600), ScheduledTagPolicyNoticeContactEmailLengthRule(max_length=16), ScheduledTagPolicyNoticeCodeLengthRule(max_length=1000)],
    )


class ScheduledTagPolicyNoticeStore(Protocol):
    """Keeps scheduled tag policy notices by code."""

    def find(self, code: str) -> ScheduledTagPolicyNotice | None: ...

    def save(self, item: ScheduledTagPolicyNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledTagPolicyNotice]: ...


@dataclass
class MemoryScheduledTagPolicyNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledTagPolicyNotice]
    order: list[str]

    def find(self, code: str) -> ScheduledTagPolicyNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledTagPolicyNotice) -> None:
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

    def list(self) -> list[ScheduledTagPolicyNotice]:
        out: list[ScheduledTagPolicyNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_tag_policy_notice_store() -> ScheduledTagPolicyNoticeStore:
    return MemoryScheduledTagPolicyNoticeStore(items={}, order=[])


@dataclass
class CachedScheduledTagPolicyNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledTagPolicyNoticeStore
    entries: dict[str, ScheduledTagPolicyNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledTagPolicyNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledTagPolicyNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledTagPolicyNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledTagPolicyNotice]:
        return self.inner.list()


def new_cached_scheduled_tag_policy_notice_store(
    inner: MemoryScheduledTagPolicyNoticeStore,
    ttl: int,
    clock: Clock,
) -> ScheduledTagPolicyNoticeStore:
    return CachedScheduledTagPolicyNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledTagPolicyNoticeQuery:
    """Selects scheduled tag policy notices. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledTagPolicyNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledTagPolicyNotice]) -> list[ScheduledTagPolicyNotice]:
        matched: list[ScheduledTagPolicyNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_tag_policy_notices(
    store: ScheduledTagPolicyNoticeStore,
    query: ScheduledTagPolicyNoticeQuery,
) -> list[ScheduledTagPolicyNotice]:
    return query.apply(store.list())


class ScheduledTagPolicyNoticeStep(Protocol):
    """One step of the scheduled tag policy notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledTagPolicyNotice, value: float) -> float: ...


@dataclass
class FlaggedScheduledTagPolicyNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledTagPolicyNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledTagPolicyNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledTagPolicyNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledTagPolicyNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledTagPolicyNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledTagPolicyNoticeWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ScheduledTagPolicyNotice, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class ScheduledTagPolicyNoticeEngine:
    """Runs the scheduled tag policy notice steps in order and keeps a trace of each."""

    steps: list[ScheduledTagPolicyNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledTagPolicyNotice) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledTagPolicyNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_tag_policy_notice_engine(flags: Registry) -> ScheduledTagPolicyNoticeEngine:
    return ScheduledTagPolicyNoticeEngine(
        steps=[FlaggedScheduledTagPolicyNoticeAdjuster(flags=flags, flag="scheduled-tag-policy-notice-scheduled", percent=1.7), MinimumScheduledTagPolicyNoticeAdjuster(minimum=41.0), PercentScheduledTagPolicyNoticeAdjuster(percent=-11.8), ScheduledTagPolicyNoticeWeightOffsetAdjuster(weight=1.08)],
        trace=[],
        floor=4.0,
        ceiling=66766.2,
    )


def merge_scheduled_tag_policy_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_tag_policy_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_tag_policy_notice(score: float) -> str:
    """Names the band a scheduled tag policy notice score falls in."""
    if score < 12.6:
        return "ok"
    if score < 24.3:
        return "high"
    if score < 50.2:
        return "critical"
    if score < 64.4:
        return "medium"
    return "minimal"


def scheduled_tag_policy_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_manual_steward_mappings_for_notice(items: list[ManualStewardMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_scheduled_tag_policy_notices_from_mapping(
    items: list[ManualStewardMapping],
) -> list[ScheduledTagPolicyNotice]:
    out: list[ScheduledTagPolicyNotice] = []
    for item in items:
        derived = new_scheduled_tag_policy_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_scheduled_tag_policy_notice(item: ScheduledTagPolicyNotice) -> float:
    return strict_steward_adjustment_weight(4, True)
