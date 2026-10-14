"""Capped tag policy preferences: the record, its stores, calculation, views, and policies."""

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


class CappedTagPolicyPreferenceStatus(StrEnum):
    """Where a capped tag policy preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedTagPolicyPreference:
    """A capped tag policy preference as the tag policy team keeps it."""

    code: str
    name: str
    summary: str
    archived: bool
    null_ratio: float
    partition: str
    status: CappedTagPolicyPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTagPolicyPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedTagPolicyPreferenceStatus) -> bool:
        match self.status:
            case CappedTagPolicyPreferenceStatus.NEW:
                return next_ == CappedTagPolicyPreferenceStatus.DONE
            case CappedTagPolicyPreferenceStatus.QUEUED:
                return next_ == CappedTagPolicyPreferenceStatus.FAILED
            case CappedTagPolicyPreferenceStatus.RUNNING:
                return next_ == CappedTagPolicyPreferenceStatus.DONE or next_ == CappedTagPolicyPreferenceStatus.FAILED
            case CappedTagPolicyPreferenceStatus.DONE:
                return next_ == CappedTagPolicyPreferenceStatus.FAILED
        return False

    def move_to(self, next_: CappedTagPolicyPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped tag policy preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped tag policy preference'} {self.code}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> CappedTagPolicyPreference:
        return CappedTagPolicyPreference(
            code=self.code,
            name=self.name,
            summary=self.summary,
            archived=self.archived,
            null_ratio=self.null_ratio,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_tag_policy_preference(code: str, name: str) -> CappedTagPolicyPreference:
    """Starts a capped tag policy preference in status new."""
    return CappedTagPolicyPreference(
        code=code,
        name=name,
        summary="",
        archived=False,
        null_ratio=0.0,
        partition="",
        status=CappedTagPolicyPreferenceStatus.NEW,
    )


class CappedTagPolicyPreferenceStore(Protocol):
    """Keeps capped tag policy preferences by code."""

    def find(self, code: str) -> CappedTagPolicyPreference | None: ...

    def save(self, item: CappedTagPolicyPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedTagPolicyPreference]: ...


@dataclass
class MemoryCappedTagPolicyPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedTagPolicyPreference]
    order: list[str]

    def find(self, code: str) -> CappedTagPolicyPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedTagPolicyPreference) -> None:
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

    def list(self) -> list[CappedTagPolicyPreference]:
        out: list[CappedTagPolicyPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_tag_policy_preference_store() -> CappedTagPolicyPreferenceStore:
    return MemoryCappedTagPolicyPreferenceStore(items={}, order=[])


@dataclass
class CachedCappedTagPolicyPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedTagPolicyPreferenceStore
    entries: dict[str, CappedTagPolicyPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedTagPolicyPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedTagPolicyPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedTagPolicyPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedTagPolicyPreference]:
        return self.inner.list()


def new_cached_capped_tag_policy_preference_store(
    inner: MemoryCappedTagPolicyPreferenceStore,
    ttl: int,
    clock: Clock,
) -> CappedTagPolicyPreferenceStore:
    return CachedCappedTagPolicyPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedTagPolicyPreferenceQuery:
    """Selects capped tag policy preferences. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedTagPolicyPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedTagPolicyPreference]) -> list[CappedTagPolicyPreference]:
        matched: list[CappedTagPolicyPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_tag_policy_preferences(
    store: CappedTagPolicyPreferenceStore,
    query: CappedTagPolicyPreferenceQuery,
) -> list[CappedTagPolicyPreference]:
    return query.apply(store.list())


class CappedTagPolicyPreferenceStep(Protocol):
    """One step of the capped tag policy preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedTagPolicyPreference, value: float) -> float: ...


@dataclass
class RoundingCappedTagPolicyPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedTagPolicyPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameCappedTagPolicyPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedTagPolicyPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedTagPolicyPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedTagPolicyPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCappedTagPolicyPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedTagPolicyPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedTagPolicyPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedTagPolicyPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedTagPolicyPreferenceEngine:
    """Runs the capped tag policy preference steps in order and keeps a trace of each."""

    steps: list[CappedTagPolicyPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedTagPolicyPreference) -> float:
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

    def evaluate_all(self, items: list[CappedTagPolicyPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_tag_policy_preference_engine(flags: Registry) -> CappedTagPolicyPreferenceEngine:
    return CappedTagPolicyPreferenceEngine(
        steps=[RoundingCappedTagPolicyPreferenceAdjuster(step=5.0), NameCappedTagPolicyPreferenceAdjuster(factors={"online": 0.9}), TieredCappedTagPolicyPreferenceAdjuster(bounds=[2760.0, 4597.0, 9553.0], rates=[0.92, 0.85, 1.2]), FlaggedCappedTagPolicyPreferenceAdjuster(flags=flags, flag="capped-tag-policy-preference-global", percent=-0.3), MinimumCappedTagPolicyPreferenceAdjuster(minimum=38.3)],
        trace=[],
        floor=2.6,
        ceiling=35353.4,
    )


@dataclass
class CappedTagPolicyPreferenceView:
    """How screens and exports show a capped tag policy preference."""

    code_text: str
    name: str
    summary_text: str
    archived: str
    null_ratio: str
    partition: str
    status_label: str


def to_capped_tag_policy_preference_view(item: CappedTagPolicyPreference) -> CappedTagPolicyPreferenceView:
    return CappedTagPolicyPreferenceView(
        code_text=item.code,
        name=item.name,
        summary_text=truncate(item.summary, 64),
        archived=f"{item.archived}",
        null_ratio=format(item.null_ratio, ".2f"),
        partition=truncate(item.partition, 64),
        status_label=f"{item.status}".upper(),
    )


def to_capped_tag_policy_preference_views(
    items: list[CappedTagPolicyPreference],
) -> list[CappedTagPolicyPreferenceView]:
    views: list[CappedTagPolicyPreferenceView] = []
    for item in items:
        views.append(to_capped_tag_policy_preference_view(item))
    return views


def sum_capped_tag_policy_preference_view(view: CappedTagPolicyPreferenceView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    return parsed_null_ratio


def normalize_capped_tag_policy_preference_code(code: str) -> str:
    """Puts a capped tag policy preference code in its canonical CTPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CTPP-"):
        return clean
    return f"CTPP-{clean.replace(' ', '-')}"


def probe_capped_tag_policy_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-tag-policy-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
