"""Sync run overrides: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SyncRunOverrideStatus(StrEnum):
    """Where a sync run override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SyncRunOverride:
    """A sync run override as the sync run team keeps it."""

    code: str
    name: str
    limit: int
    channel: str
    revision: int
    discount: float
    status: SyncRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SyncRunOverrideStatus) -> bool:
        match self.status:
            case SyncRunOverrideStatus.PROPOSED:
                return next_ == SyncRunOverrideStatus.APPROVED or next_ == SyncRunOverrideStatus.WITHDRAWN
            case SyncRunOverrideStatus.APPROVED:
                match next_:
                    case SyncRunOverrideStatus.REJECTED | SyncRunOverrideStatus.WITHDRAWN:
                        return True
                return False
            case SyncRunOverrideStatus.REJECTED:
                return next_ == SyncRunOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: SyncRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'sync run override'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.revision) - self.discount, 2)

    def copy(self) -> SyncRunOverride:
        return SyncRunOverride(
            code=self.code,
            name=self.name,
            limit=self.limit,
            channel=self.channel,
            revision=self.revision,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_sync_run_override(code: str, name: str) -> SyncRunOverride:
    """Starts a sync run override in status proposed."""
    return SyncRunOverride(
        code=code,
        name=name,
        limit=0,
        channel="",
        revision=0,
        discount=0.0,
        status=SyncRunOverrideStatus.PROPOSED,
    )


class SyncRunOverrideRule(Protocol):
    """A rule a sync run override must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunOverride) -> list[str]: ...


@dataclass
class SyncRunOverrideCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunOverrideRequiredNameRule:
    message: str

    def check(self, item: SyncRunOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunOverrideRequiredChannelRule:
    message: str

    def check(self, item: SyncRunOverride) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunOverrideRequiredCodeRule:
    message: str

    def check(self, item: SyncRunOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunOverrideRevisionRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunOverride) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunOverrideValidator:
    """Runs every rule of a sync run override."""

    rules: list[SyncRunOverrideRule]

    def validate(self, item: SyncRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_override_validator() -> SyncRunOverrideValidator:
    return SyncRunOverrideValidator(
        rules=[SyncRunOverrideCodeLengthRule(max_length=16), SyncRunOverrideRequiredNameRule(message="sync run override needs this field"), SyncRunOverrideRequiredChannelRule(message="sync run override needs this field"), SyncRunOverrideRequiredCodeRule(message="sync run override needs an entry"), SyncRunOverrideRevisionRangeRule(min=255, max=3600)],
    )


class SyncRunOverrideStore(Protocol):
    """Keeps sync run overrides by code."""

    def find(self, code: str) -> SyncRunOverride | None: ...

    def save(self, item: SyncRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunOverride]: ...


@dataclass
class MemorySyncRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunOverride]
    order: list[str]

    def find(self, code: str) -> SyncRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunOverride) -> None:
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

    def list(self) -> list[SyncRunOverride]:
        out: list[SyncRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_override_store() -> SyncRunOverrideStore:
    return MemorySyncRunOverrideStore(items={}, order=[])


@dataclass
class CachedSyncRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunOverrideStore
    entries: dict[str, SyncRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunOverride]:
        return self.inner.list()


def new_cached_sync_run_override_store(
    inner: MemorySyncRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> SyncRunOverrideStore:
    return CachedSyncRunOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunOverrideQuery:
    """Selects sync run overrides. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunOverride]) -> list[SyncRunOverride]:
        matched: list[SyncRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_overrides(store: SyncRunOverrideStore, query: SyncRunOverrideQuery) -> list[SyncRunOverride]:
    return query.apply(store.list())


class SyncRunOverrideStep(Protocol):
    """One step of the sync run override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunOverride, value: float) -> float: ...


@dataclass
class CapSyncRunOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSyncRunOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSyncRunOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelSyncRunOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SyncRunOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSyncRunOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSyncRunOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SyncRunOverrideEngine:
    """Runs the sync run override steps in order and keeps a trace of each."""

    steps: list[SyncRunOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunOverride) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[SyncRunOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_override_engine(flags: Registry) -> SyncRunOverrideEngine:
    return SyncRunOverrideEngine(
        steps=[CapSyncRunOverrideAdjuster(cap=26983.0), FlaggedSyncRunOverrideAdjuster(flags=flags, flag="sync-run-override-default", percent=9.4), RoundingSyncRunOverrideAdjuster(step=0.1), ChannelSyncRunOverrideAdjuster(factors={"retail": 0.79, "west": 1.39, "south": 0.85}), MinimumSyncRunOverrideAdjuster(minimum=29.9), TieredSyncRunOverrideAdjuster(bounds=[633.0, 6374.0, 7345.0, 7506.0], rates=[1.15, 1.1, 0.86, 1.1])],
        trace=[],
        floor=4.5,
        ceiling=10140.7,
    )


@dataclass
class SyncRunOverrideView:
    """How screens and exports show a sync run override."""

    code_text: str
    name: str
    limit_text: str
    channel: str
    revision: str
    discount: str
    status_label: str


def to_sync_run_override_view(item: SyncRunOverride) -> SyncRunOverrideView:
    return SyncRunOverrideView(
        code_text=truncate(item.code, 80),
        name=item.name,
        limit_text=str(item.limit),
        channel=truncate(item.channel, 40),
        revision=str(item.revision),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_override_views(items: list[SyncRunOverride]) -> list[SyncRunOverrideView]:
    views: list[SyncRunOverrideView] = []
    for item in items:
        views.append(to_sync_run_override_view(item))
    return views


def sum_sync_run_override_view(view: SyncRunOverrideView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_revision = int(view.revision)
    parsed_discount = float(view.discount)
    return float(parsed_limit) + float(parsed_revision) + parsed_discount


def probe_sync_run_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def sync_run_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_sync_run_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
