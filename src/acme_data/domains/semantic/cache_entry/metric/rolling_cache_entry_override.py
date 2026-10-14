"""Rolling cache entry overrides: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_policy.capped_cache_entry_reservation import (
    classify_capped_cache_entry_reservation,
)
from acme_data.domains.semantic.cache_entry.entry_policy.strict_cache_entry_proposal import StrictCacheEntryProposal
from acme_data.domains.semantic.join_path.path_checkpoint.lenient_join_path_mapping import (
    classify_lenient_join_path_mapping,
)
from acme_data.domains.semantic.join_path.path_checkpoint.primary_join_path_checkpoint import (
    PrimaryJoinPathCheckpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingCacheEntryOverrideStatus(StrEnum):
    """Where a rolling cache entry override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingCacheEntryOverride:
    """The record of a rolling cache entry override and its current status."""

    code: str
    title: str
    maximum: float
    capacity: int
    score: float
    created_at: int
    tags: list[str]
    quantity: int
    schema_version: int
    status: RollingCacheEntryOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCacheEntryOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingCacheEntryOverrideStatus) -> bool:
        match self.status:
            case RollingCacheEntryOverrideStatus.DRAFT:
                return next_ == RollingCacheEntryOverrideStatus.CLOSED
            case RollingCacheEntryOverrideStatus.PENDING:
                return next_ == RollingCacheEntryOverrideStatus.ACTIVE or next_ == RollingCacheEntryOverrideStatus.CLOSED
            case RollingCacheEntryOverrideStatus.ACTIVE:
                return next_ == RollingCacheEntryOverrideStatus.SUSPENDED
            case RollingCacheEntryOverrideStatus.SUSPENDED:
                match next_:
                    case RollingCacheEntryOverrideStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingCacheEntryOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cache entry override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.schema_version) + float(self.quantity), 2)

    def copy(self) -> RollingCacheEntryOverride:
        return RollingCacheEntryOverride(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            capacity=self.capacity,
            score=self.score,
            created_at=self.created_at,
            tags=self.tags,
            quantity=self.quantity,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_cache_entry_override(code: str, title: str) -> RollingCacheEntryOverride:
    """Starts a rolling cache entry override in status draft."""
    return RollingCacheEntryOverride(
        code=code,
        title=title,
        maximum=0.0,
        capacity=0,
        score=0.0,
        created_at=0,
        tags=[],
        quantity=0,
        schema_version=0,
        status=RollingCacheEntryOverrideStatus.DRAFT,
    )


class RollingCacheEntryOverrideRule(Protocol):
    """A rule a rolling cache entry override must pass. Check returns its problems, or none."""

    def check(self, item: RollingCacheEntryOverride) -> list[str]: ...


@dataclass
class RollingCacheEntryOverrideCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingCacheEntryOverride) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class RollingCacheEntryOverrideTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RollingCacheEntryOverride) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RollingCacheEntryOverrideRequiredCodeRule:
    message: str

    def check(self, item: RollingCacheEntryOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCacheEntryOverrideValidator:
    """Runs every rule of a rolling cache entry override."""

    rules: list[RollingCacheEntryOverrideRule]

    def validate(self, item: RollingCacheEntryOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCacheEntryOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCacheEntryOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_cache_entry_override_validator() -> RollingCacheEntryOverrideValidator:
    return RollingCacheEntryOverrideValidator(
        rules=[RollingCacheEntryOverrideCreatedAtRangeRule(min=120, max=255), RollingCacheEntryOverrideTagsLimitRule(max_count=3600, banned=[]), RollingCacheEntryOverrideRequiredCodeRule(message="rolling cache entry override needs an entry")],
    )


class RollingCacheEntryOverrideStore(Protocol):
    """Keeps rolling cache entry overrides by code."""

    def find(self, code: str) -> RollingCacheEntryOverride | None: ...

    def save(self, item: RollingCacheEntryOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingCacheEntryOverride]: ...


@dataclass
class MemoryRollingCacheEntryOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingCacheEntryOverride]
    order: list[str]

    def find(self, code: str) -> RollingCacheEntryOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingCacheEntryOverride) -> None:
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

    def list(self) -> list[RollingCacheEntryOverride]:
        out: list[RollingCacheEntryOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_cache_entry_override_store() -> RollingCacheEntryOverrideStore:
    return MemoryRollingCacheEntryOverrideStore(items={}, order=[])


@dataclass
class CachedRollingCacheEntryOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingCacheEntryOverrideStore
    entries: dict[str, RollingCacheEntryOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingCacheEntryOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingCacheEntryOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingCacheEntryOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingCacheEntryOverride]:
        return self.inner.list()


def new_cached_rolling_cache_entry_override_store(
    inner: MemoryRollingCacheEntryOverrideStore,
    ttl: int,
    clock: Clock,
) -> RollingCacheEntryOverrideStore:
    return CachedRollingCacheEntryOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingCacheEntryOverrideQuery:
    """Selects rolling cache entry overrides. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingCacheEntryOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingCacheEntryOverride]) -> list[RollingCacheEntryOverride]:
        matched: list[RollingCacheEntryOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_cache_entry_overrides(
    store: RollingCacheEntryOverrideStore,
    query: RollingCacheEntryOverrideQuery,
) -> list[RollingCacheEntryOverride]:
    return query.apply(store.list())


class RollingCacheEntryOverrideAdjuster(Protocol):
    """One step of the rolling cache entry override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCacheEntryOverride, value: float) -> float: ...


@dataclass
class FlaggedRollingCacheEntryOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCacheEntryOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingCacheEntryOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingCacheEntryOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingCacheEntryOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingCacheEntryOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingCacheEntryOverrideMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: RollingCacheEntryOverride, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class MinimumRollingCacheEntryOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingCacheEntryOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleRollingCacheEntryOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingCacheEntryOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingCacheEntryOverrideEngine:
    """Runs the rolling cache entry override steps in order and keeps a trace of each."""

    steps: list[RollingCacheEntryOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingCacheEntryOverride) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCacheEntryOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_cache_entry_override_engine(flags: Registry) -> RollingCacheEntryOverrideEngine:
    return RollingCacheEntryOverrideEngine(
        steps=[FlaggedRollingCacheEntryOverrideAdjuster(flags=flags, flag="rolling-cache-entry-override-regional", percent=-0.8), PercentRollingCacheEntryOverrideAdjuster(percent=-6.3), CapRollingCacheEntryOverrideAdjuster(cap=23503.0), RollingCacheEntryOverrideMaximumOffsetAdjuster(weight=1.76), MinimumRollingCacheEntryOverrideAdjuster(minimum=20.5), TitleRollingCacheEntryOverrideAdjuster(factors={"central": 1.17, "west": 1.12})],
        trace=[],
        floor=1.3,
        ceiling=98700.9,
    )


@dataclass
class RollingCacheEntryOverrideView:
    """How screens and exports show a rolling cache entry override."""

    code: str
    title: str
    maximum: str
    capacity: str
    score: str
    created_at: str
    quantity_text: str
    schema_version_text: str
    status_label: str


def to_rolling_cache_entry_override_view(item: RollingCacheEntryOverride) -> RollingCacheEntryOverrideView:
    return RollingCacheEntryOverrideView(
        code=item.code,
        title=item.title,
        maximum=format(item.maximum, ".2f"),
        capacity=str(item.capacity),
        score=format(item.score, ".2f"),
        created_at=str(item.created_at),
        quantity_text=str(item.quantity),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_cache_entry_override_views(
    items: list[RollingCacheEntryOverride],
) -> list[RollingCacheEntryOverrideView]:
    views: list[RollingCacheEntryOverrideView] = []
    for item in items:
        views.append(to_rolling_cache_entry_override_view(item))
    return views


def sum_rolling_cache_entry_override_view(view: RollingCacheEntryOverrideView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_capacity = int(view.capacity)
    parsed_score = float(view.score)
    return parsed_maximum + float(parsed_capacity) + parsed_score


@dataclass
class RollingCacheEntryOverrideWorkflow:
    """Moves rolling cache entry overrides through their life cycle and keeps a journal of what it did."""

    store: RollingCacheEntryOverrideStore
    validator: RollingCacheEntryOverrideValidator
    clock: Clock
    journal: list[str]
    engine: RollingCacheEntryOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cache entry override {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingCacheEntryOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cache entry override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingCacheEntryOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling cache entry override {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_rolling_cache_entry_override_workflow(
    store: RollingCacheEntryOverrideStore,
    clock: Clock,
    flags: Registry,
) -> RollingCacheEntryOverrideWorkflow:
    return RollingCacheEntryOverrideWorkflow(
        store=store,
        validator=default_rolling_cache_entry_override_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_cache_entry_override_engine(flags),
    )


def merge_rolling_cache_entry_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_cache_entry_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-cache-entry-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_cache_entry_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91131.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91131.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rolling_cache_entry_override(score: float) -> str:
    """Names the band a rolling cache entry override score falls in."""
    if score < 43.0:
        return "watch"
    if score < 99.3:
        return "high"
    return "elevated"


def summarize_strict_cache_entry_proposals_for_override(items: list[StrictCacheEntryProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_rolling_cache_entry_overrides_from_proposal(
    items: list[StrictCacheEntryProposal],
) -> list[RollingCacheEntryOverride]:
    out: list[RollingCacheEntryOverride] = []
    for item in items:
        derived = new_rolling_cache_entry_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_rolling_cache_entry_override(item: RollingCacheEntryOverride) -> str:
    return classify_capped_cache_entry_reservation(item.projected_value())


def summarize_primary_join_path_checkpoints_for_override(
    items: list[PrimaryJoinPathCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_rolling_cache_entry_overrides_from_checkpoint(
    items: list[PrimaryJoinPathCheckpoint],
) -> list[RollingCacheEntryOverride]:
    out: list[RollingCacheEntryOverride] = []
    for item in items:
        derived = new_rolling_cache_entry_override(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_rolling_cache_entry_override(item: RollingCacheEntryOverride) -> str:
    return classify_lenient_join_path_mapping(item.projected_value())
