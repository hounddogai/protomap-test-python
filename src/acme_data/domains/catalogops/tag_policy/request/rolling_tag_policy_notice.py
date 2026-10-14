"""Rolling tag policy notices: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class RollingTagPolicyNoticeStatus(StrEnum):
    """Where a rolling tag policy notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingTagPolicyNotice:
    """A rolling tag policy notice as the tag policy team keeps it."""

    code: str
    title: str
    starts_at: int
    updated_at: int
    channel: str
    version: int
    locale: str
    currency: str
    status: RollingTagPolicyNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTagPolicyNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingTagPolicyNoticeStatus) -> bool:
        match self.status:
            case RollingTagPolicyNoticeStatus.PLANNED:
                return next_ == RollingTagPolicyNoticeStatus.COMPLETED
            case RollingTagPolicyNoticeStatus.SCHEDULED:
                match next_:
                    case RollingTagPolicyNoticeStatus.IN_PROGRESS:
                        return True
                return False
            case RollingTagPolicyNoticeStatus.IN_PROGRESS:
                return next_ == RollingTagPolicyNoticeStatus.COMPLETED
            case RollingTagPolicyNoticeStatus.COMPLETED:
                match next_:
                    case RollingTagPolicyNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingTagPolicyNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling tag policy notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'rolling tag policy notice'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.version) + float(self.updated_at), 2)

    def copy(self) -> RollingTagPolicyNotice:
        return RollingTagPolicyNotice(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            updated_at=self.updated_at,
            channel=self.channel,
            version=self.version,
            locale=self.locale,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_tag_policy_notice(code: str, title: str) -> RollingTagPolicyNotice:
    """Starts a rolling tag policy notice in status planned."""
    return RollingTagPolicyNotice(
        code=code,
        title=title,
        starts_at=0,
        updated_at=0,
        channel="",
        version=0,
        locale="",
        currency="",
        status=RollingTagPolicyNoticeStatus.PLANNED,
    )


class RollingTagPolicyNoticeRule(Protocol):
    """A rule a rolling tag policy notice must pass. Check returns its problems, or none."""

    def check(self, item: RollingTagPolicyNotice) -> list[str]: ...


@dataclass
class RollingTagPolicyNoticeVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingTagPolicyNotice) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTagPolicyNoticeRequiredCodeRule:
    message: str

    def check(self, item: RollingTagPolicyNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTagPolicyNoticeRequiredTitleRule:
    message: str

    def check(self, item: RollingTagPolicyNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTagPolicyNoticeStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingTagPolicyNotice) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTagPolicyNoticeTitleLengthRule:
    max_length: int

    def check(self, item: RollingTagPolicyNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTagPolicyNoticeCodePrefixRule:
    prefix: str

    def check(self, item: RollingTagPolicyNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingTagPolicyNoticeValidator:
    """Runs every rule of a rolling tag policy notice."""

    rules: list[RollingTagPolicyNoticeRule]

    def validate(self, item: RollingTagPolicyNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingTagPolicyNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTagPolicyNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_tag_policy_notice_validator() -> RollingTagPolicyNoticeValidator:
    return RollingTagPolicyNoticeValidator(
        rules=[RollingTagPolicyNoticeVersionRangeRule(min=3600, max=86400), RollingTagPolicyNoticeRequiredCodeRule(message="rolling tag policy notice needs an entry"), RollingTagPolicyNoticeRequiredTitleRule(message="rolling tag policy notice needs an entry"), RollingTagPolicyNoticeStartsAtRangeRule(min=255, max=86400), RollingTagPolicyNoticeTitleLengthRule(max_length=32), RollingTagPolicyNoticeCodePrefixRule(prefix="REF")],
    )


class RollingTagPolicyNoticeStore(Protocol):
    """Keeps rolling tag policy notices by code."""

    def find(self, code: str) -> RollingTagPolicyNotice | None: ...

    def save(self, item: RollingTagPolicyNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTagPolicyNotice]: ...


@dataclass
class MemoryRollingTagPolicyNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTagPolicyNotice]
    order: list[str]

    def find(self, code: str) -> RollingTagPolicyNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTagPolicyNotice) -> None:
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

    def list(self) -> list[RollingTagPolicyNotice]:
        out: list[RollingTagPolicyNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_tag_policy_notice_store() -> RollingTagPolicyNoticeStore:
    return MemoryRollingTagPolicyNoticeStore(items={}, order=[])


@dataclass
class CachedRollingTagPolicyNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTagPolicyNoticeStore
    entries: dict[str, RollingTagPolicyNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTagPolicyNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTagPolicyNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTagPolicyNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTagPolicyNotice]:
        return self.inner.list()


def new_cached_rolling_tag_policy_notice_store(
    inner: MemoryRollingTagPolicyNoticeStore,
    ttl: int,
    clock: Clock,
) -> RollingTagPolicyNoticeStore:
    return CachedRollingTagPolicyNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingTagPolicyNoticeQuery:
    """Selects rolling tag policy notices. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTagPolicyNotice) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTagPolicyNotice]) -> list[RollingTagPolicyNotice]:
        matched: list[RollingTagPolicyNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_tag_policy_notices(
    store: RollingTagPolicyNoticeStore,
    query: RollingTagPolicyNoticeQuery,
) -> list[RollingTagPolicyNotice]:
    return query.apply(store.list())


class RollingTagPolicyNoticeAdjuster(Protocol):
    """One step of the rolling tag policy notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTagPolicyNotice, value: float) -> float: ...


@dataclass
class TieredRollingTagPolicyNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingTagPolicyNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingTagPolicyNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingTagPolicyNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelRollingTagPolicyNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RollingTagPolicyNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingTagPolicyNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingTagPolicyNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingTagPolicyNoticeEngine:
    """Runs the rolling tag policy notice steps in order and keeps a trace of each."""

    steps: list[RollingTagPolicyNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingTagPolicyNotice) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingTagPolicyNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_tag_policy_notice_engine(flags: Registry) -> RollingTagPolicyNoticeEngine:
    return RollingTagPolicyNoticeEngine(
        steps=[TieredRollingTagPolicyNoticeAdjuster(bounds=[4506.0, 7033.0, 7089.0, 9217.0], rates=[1.17, 0.99, 1.12, 1.02]), FlaggedRollingTagPolicyNoticeAdjuster(flags=flags, flag="rolling-tag-policy-notice-strict", percent=-7.5), ChannelRollingTagPolicyNoticeAdjuster(factors={"west": 0.85}), PercentRollingTagPolicyNoticeAdjuster(percent=13.2)],
        trace=[],
        floor=0.5,
        ceiling=16771.4,
    )


@dataclass
class RollingTagPolicyNoticeCoordinator:
    """Moves rolling tag policy notices through their life cycle and keeps a journal of what it did."""

    store: RollingTagPolicyNoticeStore
    validator: RollingTagPolicyNoticeValidator
    clock: Clock
    journal: list[str]
    engine: RollingTagPolicyNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling tag policy notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingTagPolicyNoticeStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling tag policy notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingTagPolicyNoticeStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling tag policy notice {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_tag_policy_notice_coordinator(
    store: RollingTagPolicyNoticeStore,
    clock: Clock,
    flags: Registry,
) -> RollingTagPolicyNoticeCoordinator:
    return RollingTagPolicyNoticeCoordinator(
        store=store,
        validator=default_rolling_tag_policy_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_tag_policy_notice_engine(flags),
    )


def normalize_rolling_tag_policy_notice_code(code: str) -> str:
    """Puts a rolling tag policy notice code in its canonical RTPN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTPN-"):
        return clean
    return f"RTPN-{clean.replace(' ', '-')}"


def merge_rolling_tag_policy_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
