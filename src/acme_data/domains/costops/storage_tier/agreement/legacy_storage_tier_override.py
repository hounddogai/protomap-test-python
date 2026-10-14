"""Legacy storage tier overrides: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyStorageTierOverrideStatus(StrEnum):
    """Where a legacy storage tier override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyStorageTierOverride:
    """A legacy storage tier override. Its code is unique within a tenant."""

    code: str
    title: str
    feature_name: str
    watermark: int
    ceiling: float
    approved: bool
    status: LegacyStorageTierOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyStorageTierOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyStorageTierOverrideStatus) -> bool:
        match self.status:
            case LegacyStorageTierOverrideStatus.REQUESTED:
                match next_:
                    case LegacyStorageTierOverrideStatus.GRANTED | LegacyStorageTierOverrideStatus.REVOKED:
                        return True
                return False
            case LegacyStorageTierOverrideStatus.GRANTED:
                return next_ == LegacyStorageTierOverrideStatus.REVOKED or next_ == LegacyStorageTierOverrideStatus.EXPIRED
            case LegacyStorageTierOverrideStatus.REVOKED:
                match next_:
                    case LegacyStorageTierOverrideStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyStorageTierOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy storage tier override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy storage tier override'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.watermark) - self.ceiling, 2)

    def copy(self) -> LegacyStorageTierOverride:
        return LegacyStorageTierOverride(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            watermark=self.watermark,
            ceiling=self.ceiling,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_storage_tier_override(code: str, title: str) -> LegacyStorageTierOverride:
    """Starts a legacy storage tier override in status requested."""
    return LegacyStorageTierOverride(
        code=code,
        title=title,
        feature_name="",
        watermark=0,
        ceiling=0.0,
        approved=False,
        status=LegacyStorageTierOverrideStatus.REQUESTED,
    )


class LegacyStorageTierOverrideStore(Protocol):
    """Keeps legacy storage tier overrides by code."""

    def find(self, code: str) -> LegacyStorageTierOverride | None: ...

    def save(self, item: LegacyStorageTierOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyStorageTierOverride]: ...


@dataclass
class MemoryLegacyStorageTierOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyStorageTierOverride]
    order: list[str]

    def find(self, code: str) -> LegacyStorageTierOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyStorageTierOverride) -> None:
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

    def list(self) -> list[LegacyStorageTierOverride]:
        out: list[LegacyStorageTierOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_storage_tier_override_store() -> LegacyStorageTierOverrideStore:
    return MemoryLegacyStorageTierOverrideStore(items={}, order=[])


@dataclass
class CachedLegacyStorageTierOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyStorageTierOverrideStore
    entries: dict[str, LegacyStorageTierOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyStorageTierOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyStorageTierOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyStorageTierOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyStorageTierOverride]:
        return self.inner.list()


def new_cached_legacy_storage_tier_override_store(
    inner: MemoryLegacyStorageTierOverrideStore,
    ttl: int,
    clock: Clock,
) -> LegacyStorageTierOverrideStore:
    return CachedLegacyStorageTierOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyStorageTierOverrideQuery:
    """Selects legacy storage tier overrides. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyStorageTierOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyStorageTierOverride]) -> list[LegacyStorageTierOverride]:
        matched: list[LegacyStorageTierOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_storage_tier_overrides(
    store: LegacyStorageTierOverrideStore,
    query: LegacyStorageTierOverrideQuery,
) -> list[LegacyStorageTierOverride]:
    return query.apply(store.list())


class LegacyStorageTierOverrideAdjuster(Protocol):
    """One step of the legacy storage tier override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyStorageTierOverride, value: float) -> float: ...


@dataclass
class MinimumLegacyStorageTierOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyStorageTierOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLegacyStorageTierOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyStorageTierOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyStorageTierOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyStorageTierOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyStorageTierOverrideWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: LegacyStorageTierOverride, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class RoundingLegacyStorageTierOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyStorageTierOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyStorageTierOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyStorageTierOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyStorageTierOverrideEngine:
    """Runs the legacy storage tier override steps in order and keeps a trace of each."""

    steps: list[LegacyStorageTierOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyStorageTierOverride) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[LegacyStorageTierOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_storage_tier_override_engine(flags: Registry) -> LegacyStorageTierOverrideEngine:
    return LegacyStorageTierOverrideEngine(
        steps=[MinimumLegacyStorageTierOverrideAdjuster(minimum=13.0), PercentLegacyStorageTierOverrideAdjuster(percent=21.1), CapLegacyStorageTierOverrideAdjuster(cap=18558.0), LegacyStorageTierOverrideWatermarkOffsetAdjuster(weight=1.9), RoundingLegacyStorageTierOverrideAdjuster(step=0.05), FlaggedLegacyStorageTierOverrideAdjuster(flags=flags, flag="legacy-storage-tier-override-scheduled", percent=7.6)],
        trace=[],
        floor=1.0,
        ceiling=91846.0,
    )


@dataclass
class LegacyStorageTierOverrideView:
    """How screens and exports show a legacy storage tier override."""

    code: str
    title_text: str
    feature_name: str
    watermark_text: str
    ceiling_text: str
    approved: str
    status_label: str


def to_legacy_storage_tier_override_view(item: LegacyStorageTierOverride) -> LegacyStorageTierOverrideView:
    return LegacyStorageTierOverrideView(
        code=item.code,
        title_text=item.title,
        feature_name=truncate(item.feature_name, 64),
        watermark_text=str(item.watermark),
        ceiling_text=format(item.ceiling, ".2f"),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_storage_tier_override_views(
    items: list[LegacyStorageTierOverride],
) -> list[LegacyStorageTierOverrideView]:
    views: list[LegacyStorageTierOverrideView] = []
    for item in items:
        views.append(to_legacy_storage_tier_override_view(item))
    return views


def sum_legacy_storage_tier_override_view(view: LegacyStorageTierOverrideView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_watermark) + parsed_ceiling


def legacy_storage_tier_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def legacy_storage_tier_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_legacy_storage_tier_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-storage-tier-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_storage_tier_override_code(code: str) -> str:
    """Puts a legacy storage tier override code in its canonical LSTO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSTO-"):
        return clean
    return f"LSTO-{clean.replace(' ', '-')}"
