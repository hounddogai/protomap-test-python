"""Replay bundles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ReplayBundleStatus(StrEnum):
    """Where a replay bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ReplayBundle:
    """The record of a replay bundle and its current status."""

    code: str
    label: str
    feature_name: str
    score: float
    reviewer: str
    status: ReplayBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayBundleStatus) -> bool:
        match self.status:
            case ReplayBundleStatus.REQUESTED:
                return next_ == ReplayBundleStatus.REVOKED or next_ == ReplayBundleStatus.EXPIRED
            case ReplayBundleStatus.GRANTED:
                match next_:
                    case ReplayBundleStatus.REVOKED | ReplayBundleStatus.EXPIRED:
                        return True
                return False
            case ReplayBundleStatus.REVOKED:
                return next_ == ReplayBundleStatus.EXPIRED
        return False

    def move_to(self, next_: ReplayBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ReplayBundle:
        return ReplayBundle(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            score=self.score,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_replay_bundle(code: str, label: str) -> ReplayBundle:
    """Starts a replay bundle in status requested."""
    return ReplayBundle(
        code=code,
        label=label,
        feature_name="",
        score=0.0,
        reviewer="",
        status=ReplayBundleStatus.REQUESTED,
    )


class ReplayBundleStore(Protocol):
    """Keeps replay bundles by code."""

    def find(self, code: str) -> ReplayBundle | None: ...

    def save(self, item: ReplayBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayBundle]: ...


@dataclass
class MemoryReplayBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayBundle]
    order: list[str]

    def find(self, code: str) -> ReplayBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayBundle) -> None:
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

    def list(self) -> list[ReplayBundle]:
        out: list[ReplayBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_bundle_store() -> ReplayBundleStore:
    return MemoryReplayBundleStore(items={}, order=[])


@dataclass
class CachedReplayBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayBundleStore
    entries: dict[str, ReplayBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayBundle]:
        return self.inner.list()


def new_cached_replay_bundle_store(inner: MemoryReplayBundleStore, ttl: int, clock: Clock) -> ReplayBundleStore:
    return CachedReplayBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayBundleQuery:
    """Selects replay bundles. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayBundle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayBundle]) -> list[ReplayBundle]:
        matched: list[ReplayBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_bundles(store: ReplayBundleStore, query: ReplayBundleQuery) -> list[ReplayBundle]:
    return query.apply(store.list())


class ReplayBundleAdjuster(Protocol):
    """One step of the replay bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayBundle, value: float) -> float: ...


@dataclass
class ReplayBundleScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ReplayBundle, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingReplayBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredReplayBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentReplayBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelReplayBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ReplayBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ReplayBundleEngine:
    """Runs the replay bundle steps in order and keeps a trace of each."""

    steps: list[ReplayBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ReplayBundle) -> float:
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

    def evaluate_all(self, items: list[ReplayBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_replay_bundle_engine() -> ReplayBundleEngine:
    return ReplayBundleEngine(
        steps=[ReplayBundleScoreOffsetAdjuster(weight=1.73), RoundingReplayBundleAdjuster(step=0.05), TieredReplayBundleAdjuster(bounds=[808.0, 3347.0, 5154.0], rates=[0.8, 1.16, 1.14]), PercentReplayBundleAdjuster(percent=-22.4), LabelReplayBundleAdjuster(factors={"south": 1.38})],
        trace=[],
        floor=4.5,
        ceiling=33648.6,
    )


@dataclass
class ReplayBundleView:
    """How screens and exports show a replay bundle."""

    code: str
    label_text: str
    feature_name: str
    score: str
    reviewer_text: str
    status_label: str


def to_replay_bundle_view(item: ReplayBundle) -> ReplayBundleView:
    return ReplayBundleView(
        code=truncate(item.code, 80),
        label_text=item.label,
        feature_name=item.feature_name,
        score=format(item.score, ".2f"),
        reviewer_text=truncate(item.reviewer, 64),
        status_label=f"{item.status}".upper(),
    )


def to_replay_bundle_views(items: list[ReplayBundle]) -> list[ReplayBundleView]:
    views: list[ReplayBundleView] = []
    for item in items:
        views.append(to_replay_bundle_view(item))
    return views


def sum_replay_bundle_view(view: ReplayBundleView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def normalize_replay_bundle_code(code: str) -> str:
    """Puts a replay bundle code in its canonical RB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RB-"):
        return clean
    return f"RB-{clean.replace(' ', '-')}"


def replay_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_replay_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
