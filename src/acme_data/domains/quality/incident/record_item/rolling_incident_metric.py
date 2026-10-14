"""Rolling incident metrics: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingIncidentMetricStatus(StrEnum):
    """Where a rolling incident metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingIncidentMetric:
    """The record of a rolling incident metric and its current status."""

    code: str
    name: str
    score: float
    ceiling: float
    region: str
    budget: float
    watermark: int
    owner_team: str
    ends_at: int
    column: str
    rate: float
    status: RollingIncidentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingIncidentMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingIncidentMetricStatus) -> bool:
        match self.status:
            case RollingIncidentMetricStatus.OPEN:
                match next_:
                    case RollingIncidentMetricStatus.IN_REVIEW | RollingIncidentMetricStatus.ARCHIVED:
                        return True
                return False
            case RollingIncidentMetricStatus.IN_REVIEW:
                return next_ == RollingIncidentMetricStatus.REOPENED or next_ == RollingIncidentMetricStatus.ARCHIVED
            case RollingIncidentMetricStatus.RESOLVED:
                return next_ == RollingIncidentMetricStatus.REOPENED
            case RollingIncidentMetricStatus.REOPENED:
                match next_:
                    case RollingIncidentMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingIncidentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling incident metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(self.rate + self.score, 2)

    def copy(self) -> RollingIncidentMetric:
        return RollingIncidentMetric(
            code=self.code,
            name=self.name,
            score=self.score,
            ceiling=self.ceiling,
            region=self.region,
            budget=self.budget,
            watermark=self.watermark,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            column=self.column,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_incident_metric(code: str, name: str) -> RollingIncidentMetric:
    """Starts a rolling incident metric in status open."""
    return RollingIncidentMetric(
        code=code,
        name=name,
        score=0.0,
        ceiling=0.0,
        region="",
        budget=0.0,
        watermark=0,
        owner_team="",
        ends_at=0,
        column="",
        rate=0.0,
        status=RollingIncidentMetricStatus.OPEN,
    )


class RollingIncidentMetricRule(Protocol):
    """A rule a rolling incident metric must pass. Check returns its problems, or none."""

    def check(self, item: RollingIncidentMetric) -> list[str]: ...


@dataclass
class RollingIncidentMetricRequiredOwnerTeamRule:
    message: str

    def check(self, item: RollingIncidentMetric) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIncidentMetricRequiredRegionRule:
    message: str

    def check(self, item: RollingIncidentMetric) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIncidentMetricWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollingIncidentMetric) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingIncidentMetricValidator:
    """Runs every rule of a rolling incident metric."""

    rules: list[RollingIncidentMetricRule]

    def validate(self, item: RollingIncidentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingIncidentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingIncidentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_incident_metric_validator() -> RollingIncidentMetricValidator:
    return RollingIncidentMetricValidator(
        rules=[RollingIncidentMetricRequiredOwnerTeamRule(message="rolling incident metric needs a value"), RollingIncidentMetricRequiredRegionRule(message="rolling incident metric needs this field"), RollingIncidentMetricWatermarkRangeRule(min=64, max=255)],
    )


class RollingIncidentMetricStore(Protocol):
    """Keeps rolling incident metrics by code."""

    def find(self, code: str) -> RollingIncidentMetric | None: ...

    def save(self, item: RollingIncidentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingIncidentMetric]: ...


@dataclass
class MemoryRollingIncidentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingIncidentMetric]
    order: list[str]

    def find(self, code: str) -> RollingIncidentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingIncidentMetric) -> None:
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

    def list(self) -> list[RollingIncidentMetric]:
        out: list[RollingIncidentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_incident_metric_store() -> RollingIncidentMetricStore:
    return MemoryRollingIncidentMetricStore(items={}, order=[])


@dataclass
class CachedRollingIncidentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingIncidentMetricStore
    entries: dict[str, RollingIncidentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingIncidentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingIncidentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingIncidentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingIncidentMetric]:
        return self.inner.list()


def new_cached_rolling_incident_metric_store(
    inner: MemoryRollingIncidentMetricStore,
    ttl: int,
    clock: Clock,
) -> RollingIncidentMetricStore:
    return CachedRollingIncidentMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingIncidentMetricQuery:
    """Selects rolling incident metrics. Empty fields match all."""

    region: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingIncidentMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingIncidentMetric]) -> list[RollingIncidentMetric]:
        matched: list[RollingIncidentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_incident_metrics(
    store: RollingIncidentMetricStore,
    query: RollingIncidentMetricQuery,
) -> list[RollingIncidentMetric]:
    return query.apply(store.list())


@dataclass
class RollingIncidentMetricView:
    """How screens and exports show a rolling incident metric."""

    code: str
    name_text: str
    score_text: str
    ceiling: str
    region_text: str
    budget: str
    watermark: str
    owner_team_text: str
    ends_at: str
    column_text: str
    rate: str
    status_label: str


def to_rolling_incident_metric_view(item: RollingIncidentMetric) -> RollingIncidentMetricView:
    return RollingIncidentMetricView(
        code=item.code,
        name_text=item.name,
        score_text=format(item.score, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        region_text=item.region,
        budget=format(item.budget, ".2f"),
        watermark=str(item.watermark),
        owner_team_text=item.owner_team,
        ends_at=str(item.ends_at),
        column_text=truncate(item.column, 80),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_incident_metric_views(items: list[RollingIncidentMetric]) -> list[RollingIncidentMetricView]:
    views: list[RollingIncidentMetricView] = []
    for item in items:
        views.append(to_rolling_incident_metric_view(item))
    return views


def sum_rolling_incident_metric_view(view: RollingIncidentMetricView) -> float:
    parsed_score = float(view.score_text)
    parsed_ceiling = float(view.ceiling)
    parsed_budget = float(view.budget)
    return parsed_score + parsed_ceiling + parsed_budget


@dataclass
class RollingIncidentMetricManager:
    """Moves rolling incident metrics through their life cycle and keeps a journal of what it did."""

    store: RollingIncidentMetricStore
    validator: RollingIncidentMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling incident metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingIncidentMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling incident metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingIncidentMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_incident_metric_manager(
    store: RollingIncidentMetricStore,
    clock: Clock,
) -> RollingIncidentMetricManager:
    return RollingIncidentMetricManager(
        store=store,
        validator=default_rolling_incident_metric_validator(),
        clock=clock,
        journal=[],
    )


def normalize_rolling_incident_metric_code(code: str) -> str:
    """Puts a rolling incident metric code in its canonical RIM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RIM-"):
        return clean
    return f"RIM-{clean.replace(' ', '-')}"


def merge_rolling_incident_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_incident_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-incident-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_incident_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
