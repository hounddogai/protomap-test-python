"""Replay preferences: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ReplayPreferenceStatus(StrEnum):
    """Where a replay preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ReplayPreference:
    """One replay preference, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    owner_id: str
    attributes: dict[str, str]
    unit: str
    watermark: int
    created_at: int
    weight: float
    checksum: str
    status: ReplayPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayPreferenceStatus) -> bool:
        match self.status:
            case ReplayPreferenceStatus.CREATED:
                return next_ == ReplayPreferenceStatus.PUBLISHED
            case ReplayPreferenceStatus.VALIDATED:
                match next_:
                    case ReplayPreferenceStatus.PUBLISHED:
                        return True
                return False
            case ReplayPreferenceStatus.PUBLISHED:
                match next_:
                    case ReplayPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(self.weight - float(self.watermark), 2)

    def copy(self) -> ReplayPreference:
        return ReplayPreference(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            owner_id=self.owner_id,
            attributes=self.attributes,
            unit=self.unit,
            watermark=self.watermark,
            created_at=self.created_at,
            weight=self.weight,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_replay_preference(code: str, label: str) -> ReplayPreference:
    """Starts a replay preference in status created."""
    return ReplayPreference(
        code=code,
        label=label,
        owner_team="",
        owner_id="",
        attributes={},
        unit="",
        watermark=0,
        created_at=0,
        weight=0.0,
        checksum="",
        status=ReplayPreferenceStatus.CREATED,
    )


class ReplayPreferenceRule(Protocol):
    """A rule a replay preference must pass. Check returns its problems, or none."""

    def check(self, item: ReplayPreference) -> list[str]: ...


@dataclass
class ReplayPreferenceRequiredOwnerTeamRule:
    message: str

    def check(self, item: ReplayPreference) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ReplayPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ReplayPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ReplayPreferenceValidator:
    """Runs every rule of a replay preference."""

    rules: list[ReplayPreferenceRule]

    def validate(self, item: ReplayPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_preference_validator() -> ReplayPreferenceValidator:
    return ReplayPreferenceValidator(
        rules=[ReplayPreferenceRequiredOwnerTeamRule(message="replay preference needs this field"), ReplayPreferenceCodeLengthRule(max_length=255), ReplayPreferenceAllowedCodeRule(allowed=["strict", "default", "global"])],
    )


class ReplayPreferenceStore(Protocol):
    """Keeps replay preferences by code."""

    def find(self, code: str) -> ReplayPreference | None: ...

    def save(self, item: ReplayPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayPreference]: ...


@dataclass
class MemoryReplayPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayPreference]
    order: list[str]

    def find(self, code: str) -> ReplayPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayPreference) -> None:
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

    def list(self) -> list[ReplayPreference]:
        out: list[ReplayPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_preference_store() -> ReplayPreferenceStore:
    return MemoryReplayPreferenceStore(items={}, order=[])


@dataclass
class CachedReplayPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayPreferenceStore
    entries: dict[str, ReplayPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayPreference]:
        return self.inner.list()


def new_cached_replay_preference_store(
    inner: MemoryReplayPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ReplayPreferenceStore:
    return CachedReplayPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayPreferenceQuery:
    """Selects replay preferences. Empty fields match all."""

    owner_team: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayPreference) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayPreference]) -> list[ReplayPreference]:
        matched: list[ReplayPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_preferences(store: ReplayPreferenceStore, query: ReplayPreferenceQuery) -> list[ReplayPreference]:
    return query.apply(store.list())


class ReplayPreferenceAdjuster(Protocol):
    """One step of the replay preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayPreference, value: float) -> float: ...


@dataclass
class RoundingReplayPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumReplayPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamReplayPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ReplayPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapReplayPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ReplayPreferenceWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ReplayPreference, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class ReplayPreferenceEngine:
    """Runs the replay preference steps in order and keeps a trace of each."""

    steps: list[ReplayPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ReplayPreference) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_replay_preference_engine() -> ReplayPreferenceEngine:
    return ReplayPreferenceEngine(
        steps=[RoundingReplayPreferenceAdjuster(step=0.1), MinimumReplayPreferenceAdjuster(minimum=7.5), OwnerTeamReplayPreferenceAdjuster(factors={"east": 1.0}), CapReplayPreferenceAdjuster(cap=2007.0), ReplayPreferenceWeightOffsetAdjuster(weight=0.1)],
        trace=[],
        floor=3.1,
        ceiling=36061.5,
    )


@dataclass
class ReplayPreferenceView:
    """How screens and exports show a replay preference."""

    code_text: str
    label: str
    owner_team: str
    owner_id: str
    unit_text: str
    watermark: str
    created_at: str
    weight_text: str
    checksum: str
    status_label: str


def to_replay_preference_view(item: ReplayPreference) -> ReplayPreferenceView:
    return ReplayPreferenceView(
        code_text=item.code,
        label=item.label,
        owner_team=item.owner_team,
        owner_id=item.owner_id,
        unit_text=item.unit,
        watermark=str(item.watermark),
        created_at=str(item.created_at),
        weight_text=format(item.weight, ".2f"),
        checksum=truncate(item.checksum, 120),
        status_label=f"{item.status}".upper(),
    )


def to_replay_preference_views(items: list[ReplayPreference]) -> list[ReplayPreferenceView]:
    views: list[ReplayPreferenceView] = []
    for item in items:
        views.append(to_replay_preference_view(item))
    return views


def sum_replay_preference_view(view: ReplayPreferenceView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_created_at = int(view.created_at)
    parsed_weight = float(view.weight_text)
    return float(parsed_watermark) + float(parsed_created_at) + parsed_weight


@dataclass
class ReplayPreferenceReport:
    """Totals of replay preferences by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_replay_preference_report(
    title: str,
    items: list[ReplayPreference],
    clock: Clock,
) -> ReplayPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ReplayPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def replay_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_replay_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
