"""Seasonal replay slots: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_metric.lenient_topic_metric import lenient_topic_metric_weight
from acme_data.domains.streaming.topic.topic_metric.scheduled_topic_forecast import ScheduledTopicForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalReplaySlotStatus(StrEnum):
    """Where a seasonal replay slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalReplaySlot:
    """A seasonal replay slot as the replay team keeps it."""

    code: str
    name: str
    feature_name: str
    attempts: int
    description: str
    version: int
    status: SeasonalReplaySlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalReplaySlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalReplaySlotStatus) -> bool:
        match self.status:
            case SeasonalReplaySlotStatus.PROPOSED:
                return next_ == SeasonalReplaySlotStatus.WITHDRAWN
            case SeasonalReplaySlotStatus.APPROVED:
                return next_ == SeasonalReplaySlotStatus.REJECTED
            case SeasonalReplaySlotStatus.REJECTED:
                match next_:
                    case SeasonalReplaySlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalReplaySlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal replay slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_total(self) -> float:
        return round(float(self.attempts) * float(self.version), 2)

    def copy(self) -> SeasonalReplaySlot:
        return SeasonalReplaySlot(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            attempts=self.attempts,
            description=self.description,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_replay_slot(code: str, name: str) -> SeasonalReplaySlot:
    """Starts a seasonal replay slot in status proposed."""
    return SeasonalReplaySlot(
        code=code,
        name=name,
        feature_name="",
        attempts=0,
        description="",
        version=0,
        status=SeasonalReplaySlotStatus.PROPOSED,
    )


class SeasonalReplaySlotRule(Protocol):
    """A rule a seasonal replay slot must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalReplaySlot) -> list[str]: ...


@dataclass
class SeasonalReplaySlotCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalReplaySlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalReplaySlotVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalReplaySlot) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class SeasonalReplaySlotFeatureNameLengthRule:
    max_length: int

    def check(self, item: SeasonalReplaySlot) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalReplaySlotAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: SeasonalReplaySlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is inconsistent"]
        return []


@dataclass
class SeasonalReplaySlotValidator:
    """Runs every rule of a seasonal replay slot."""

    rules: list[SeasonalReplaySlotRule]

    def validate(self, item: SeasonalReplaySlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalReplaySlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalReplaySlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_replay_slot_validator() -> SeasonalReplaySlotValidator:
    return SeasonalReplaySlotValidator(
        rules=[SeasonalReplaySlotCodePrefixRule(prefix="Q"), SeasonalReplaySlotVersionRangeRule(min=32, max=1000), SeasonalReplaySlotFeatureNameLengthRule(max_length=80), SeasonalReplaySlotAllowedDescriptionRule(allowed=["adaptive", "fallback", "tiered"])],
    )


class SeasonalReplaySlotStore(Protocol):
    """Keeps seasonal replay slots by code."""

    def find(self, code: str) -> SeasonalReplaySlot | None: ...

    def save(self, item: SeasonalReplaySlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalReplaySlot]: ...


@dataclass
class MemorySeasonalReplaySlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalReplaySlot]
    order: list[str]

    def find(self, code: str) -> SeasonalReplaySlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalReplaySlot) -> None:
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

    def list(self) -> list[SeasonalReplaySlot]:
        out: list[SeasonalReplaySlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_replay_slot_store() -> SeasonalReplaySlotStore:
    return MemorySeasonalReplaySlotStore(items={}, order=[])


@dataclass
class CachedSeasonalReplaySlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalReplaySlotStore
    entries: dict[str, SeasonalReplaySlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalReplaySlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalReplaySlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalReplaySlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalReplaySlot]:
        return self.inner.list()


def new_cached_seasonal_replay_slot_store(
    inner: MemorySeasonalReplaySlotStore,
    ttl: int,
    clock: Clock,
) -> SeasonalReplaySlotStore:
    return CachedSeasonalReplaySlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalReplaySlotQuery:
    """Selects seasonal replay slots. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalReplaySlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalReplaySlot]) -> list[SeasonalReplaySlot]:
        matched: list[SeasonalReplaySlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_replay_slots(
    store: SeasonalReplaySlotStore,
    query: SeasonalReplaySlotQuery,
) -> list[SeasonalReplaySlot]:
    return query.apply(store.list())


@dataclass
class SeasonalReplaySlotReport:
    """Totals of seasonal replay slots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_replay_slot_report(
    title: str,
    items: list[SeasonalReplaySlot],
    clock: Clock,
) -> SeasonalReplaySlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalReplaySlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_replay_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1459.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1459.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_replay_slot(score: float) -> str:
    """Names the band a seasonal replay slot score falls in."""
    if score < 29.0:
        return "elevated"
    if score < 41.1:
        return "minimal"
    if score < 88.1:
        return "high"
    return "low"


def seasonal_replay_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_scheduled_topic_forecasts_for_slot(items: list[ScheduledTopicForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_seasonal_replay_slots_from_forecast(items: list[ScheduledTopicForecast]) -> list[SeasonalReplaySlot]:
    out: list[SeasonalReplaySlot] = []
    for item in items:
        derived = new_seasonal_replay_slot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_seasonal_replay_slot(item: SeasonalReplaySlot) -> float:
    return lenient_topic_metric_weight(1, True)
