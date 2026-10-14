"""Metric overrides: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MetricOverrideStatus(StrEnum):
    """Where a metric override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MetricOverride:
    """The record of a metric override and its current status."""

    code: str
    name: str
    cost: float
    tags: list[str]
    timezone: str
    owner_team: str
    region: str
    country: str
    status: MetricOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MetricOverrideStatus) -> bool:
        match self.status:
            case MetricOverrideStatus.IDLE:
                match next_:
                    case MetricOverrideStatus.WARMING | MetricOverrideStatus.DRAINING:
                        return True
                return False
            case MetricOverrideStatus.WARMING:
                return next_ == MetricOverrideStatus.DRAINING
            case MetricOverrideStatus.READY:
                return next_ == MetricOverrideStatus.STOPPED
            case MetricOverrideStatus.DRAINING:
                return next_ == MetricOverrideStatus.STOPPED
        return False

    def move_to(self, next_: MetricOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> MetricOverride:
        return MetricOverride(
            code=self.code,
            name=self.name,
            cost=self.cost,
            tags=self.tags,
            timezone=self.timezone,
            owner_team=self.owner_team,
            region=self.region,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_metric_override(code: str, name: str) -> MetricOverride:
    """Starts a metric override in status idle."""
    return MetricOverride(
        code=code,
        name=name,
        cost=0.0,
        tags=[],
        timezone="",
        owner_team="",
        region="",
        country="",
        status=MetricOverrideStatus.IDLE,
    )


class MetricOverrideRule(Protocol):
    """A rule a metric override must pass. Check returns its problems, or none."""

    def check(self, item: MetricOverride) -> list[str]: ...


@dataclass
class MetricOverrideRequiredOwnerTeamRule:
    message: str

    def check(self, item: MetricOverride) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricOverrideCodePrefixRule:
    prefix: str

    def check(self, item: MetricOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricOverrideNameLengthRule:
    max_length: int

    def check(self, item: MetricOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricOverrideTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: MetricOverride) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class MetricOverrideAllowedCountryRule:
    allowed: list[str]

    def check(self, item: MetricOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is out of range"]
        return []


@dataclass
class MetricOverrideCostRangeRule:
    min: float
    max: float

    def check(self, item: MetricOverride) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricOverrideValidator:
    """Runs every rule of a metric override."""

    rules: list[MetricOverrideRule]

    def validate(self, item: MetricOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_override_validator() -> MetricOverrideValidator:
    return MetricOverrideValidator(
        rules=[MetricOverrideRequiredOwnerTeamRule(message="metric override needs a value"), MetricOverrideCodePrefixRule(prefix="OPS"), MetricOverrideNameLengthRule(max_length=80), MetricOverrideTagsLimitRule(max_count=16, banned=["capped"]), MetricOverrideAllowedCountryRule(allowed=[]), MetricOverrideCostRangeRule(min=2.6, max=3548.1)],
    )


class MetricOverrideStore(Protocol):
    """Keeps metric overrides by code."""

    def find(self, code: str) -> MetricOverride | None: ...

    def save(self, item: MetricOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricOverride]: ...


@dataclass
class MemoryMetricOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricOverride]
    order: list[str]

    def find(self, code: str) -> MetricOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricOverride) -> None:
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

    def list(self) -> list[MetricOverride]:
        out: list[MetricOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_override_store() -> MetricOverrideStore:
    return MemoryMetricOverrideStore(items={}, order=[])


@dataclass
class CachedMetricOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricOverrideStore
    entries: dict[str, MetricOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricOverride]:
        return self.inner.list()


def new_cached_metric_override_store(
    inner: MemoryMetricOverrideStore,
    ttl: int,
    clock: Clock,
) -> MetricOverrideStore:
    return CachedMetricOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricOverrideQuery:
    """Selects metric overrides. Empty fields match all."""

    owner_team: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricOverride) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricOverride]) -> list[MetricOverride]:
        matched: list[MetricOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_overrides(store: MetricOverrideStore, query: MetricOverrideQuery) -> list[MetricOverride]:
    return query.apply(store.list())


def metric_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87689.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87689.0:
            break
        spent += amount
        accepted += 1
    return accepted


def metric_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_metric_override(score: float) -> str:
    """Names the band a metric override score falls in."""
    if score < 47.4:
        return "low"
    if score < 80.2:
        return "medium"
    return "watch"


def probe_metric_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
