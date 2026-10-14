"""Seasonal steward quotas: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.milestone.tiered_domain_milestone import (
    TieredDomainMilestone,
    tiered_domain_milestone_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalStewardQuotaStatus(StrEnum):
    """Where a seasonal steward quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalStewardQuota:
    """One seasonal steward quota, with what the planners need to act on it."""

    code: str
    name: str
    score: float
    expires_at: int
    feature_name: str
    source: str
    tags: list[str]
    freshness_hours: int
    accuracy: float
    updated_at: int
    status: SeasonalStewardQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStewardQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalStewardQuotaStatus) -> bool:
        match self.status:
            case SeasonalStewardQuotaStatus.PROPOSED:
                return next_ == SeasonalStewardQuotaStatus.REJECTED
            case SeasonalStewardQuotaStatus.APPROVED:
                match next_:
                    case SeasonalStewardQuotaStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalStewardQuotaStatus.REJECTED:
                match next_:
                    case SeasonalStewardQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalStewardQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal steward quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.updated_at) + float(self.freshness_hours), 2)

    def copy(self) -> SeasonalStewardQuota:
        return SeasonalStewardQuota(
            code=self.code,
            name=self.name,
            score=self.score,
            expires_at=self.expires_at,
            feature_name=self.feature_name,
            source=self.source,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_steward_quota(code: str, name: str) -> SeasonalStewardQuota:
    """Starts a seasonal steward quota in status proposed."""
    return SeasonalStewardQuota(
        code=code,
        name=name,
        score=0.0,
        expires_at=0,
        feature_name="",
        source="",
        tags=[],
        freshness_hours=0,
        accuracy=0.0,
        updated_at=0,
        status=SeasonalStewardQuotaStatus.PROPOSED,
    )


class SeasonalStewardQuotaRule(Protocol):
    """A rule a seasonal steward quota must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStewardQuota) -> list[str]: ...


@dataclass
class SeasonalStewardQuotaRequiredCodeRule:
    message: str

    def check(self, item: SeasonalStewardQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStewardQuotaAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalStewardQuota) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class SeasonalStewardQuotaScoreRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalStewardQuota) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalStewardQuotaExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalStewardQuota) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalStewardQuotaFeatureNameLengthRule:
    max_length: int

    def check(self, item: SeasonalStewardQuota) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStewardQuotaValidator:
    """Runs every rule of a seasonal steward quota."""

    rules: list[SeasonalStewardQuotaRule]

    def validate(self, item: SeasonalStewardQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalStewardQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStewardQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_steward_quota_validator() -> SeasonalStewardQuotaValidator:
    return SeasonalStewardQuotaValidator(
        rules=[SeasonalStewardQuotaRequiredCodeRule(message="seasonal steward quota needs this field"), SeasonalStewardQuotaAccuracyRangeRule(min=5.2, max=4957.7), SeasonalStewardQuotaScoreRangeRule(min=4.1, max=2658.2), SeasonalStewardQuotaExpiresAtRangeRule(min=120, max=255), SeasonalStewardQuotaFeatureNameLengthRule(max_length=3600)],
    )


class SeasonalStewardQuotaStore(Protocol):
    """Keeps seasonal steward quotas by code."""

    def find(self, code: str) -> SeasonalStewardQuota | None: ...

    def save(self, item: SeasonalStewardQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStewardQuota]: ...


@dataclass
class MemorySeasonalStewardQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStewardQuota]
    order: list[str]

    def find(self, code: str) -> SeasonalStewardQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStewardQuota) -> None:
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

    def list(self) -> list[SeasonalStewardQuota]:
        out: list[SeasonalStewardQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_steward_quota_store() -> SeasonalStewardQuotaStore:
    return MemorySeasonalStewardQuotaStore(items={}, order=[])


@dataclass
class CachedSeasonalStewardQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStewardQuotaStore
    entries: dict[str, SeasonalStewardQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStewardQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStewardQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStewardQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStewardQuota]:
        return self.inner.list()


def new_cached_seasonal_steward_quota_store(
    inner: MemorySeasonalStewardQuotaStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStewardQuotaStore:
    return CachedSeasonalStewardQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStewardQuotaQuery:
    """Selects seasonal steward quotas. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStewardQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStewardQuota]) -> list[SeasonalStewardQuota]:
        matched: list[SeasonalStewardQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_steward_quotas(
    store: SeasonalStewardQuotaStore,
    query: SeasonalStewardQuotaQuery,
) -> list[SeasonalStewardQuota]:
    return query.apply(store.list())


class SeasonalStewardQuotaStep(Protocol):
    """One step of the seasonal steward quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalStewardQuota, value: float) -> float: ...


@dataclass
class PercentSeasonalStewardQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalStewardQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalStewardQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalStewardQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSeasonalStewardQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalStewardQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalStewardQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalStewardQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceSeasonalStewardQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalStewardQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalStewardQuotaEngine:
    """Runs the seasonal steward quota steps in order and keeps a trace of each."""

    steps: list[SeasonalStewardQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalStewardQuota) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalStewardQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_steward_quota_engine() -> SeasonalStewardQuotaEngine:
    return SeasonalStewardQuotaEngine(
        steps=[PercentSeasonalStewardQuotaAdjuster(percent=-7.4), RoundingSeasonalStewardQuotaAdjuster(step=0.5), MinimumSeasonalStewardQuotaAdjuster(minimum=49.6), TieredSeasonalStewardQuotaAdjuster(bounds=[2093.0, 4933.0, 7363.0, 9268.0], rates=[1.18, 0.94, 0.82, 0.99]), SourceSeasonalStewardQuotaAdjuster(factors={"north": 1.2})],
        trace=[],
        floor=0.8,
        ceiling=95551.6,
    )


@dataclass
class SeasonalStewardQuotaView:
    """How screens and exports show a seasonal steward quota."""

    code: str
    name: str
    score: str
    expires_at: str
    feature_name: str
    source: str
    freshness_hours: str
    accuracy_text: str
    updated_at: str
    status_label: str


def to_seasonal_steward_quota_view(item: SeasonalStewardQuota) -> SeasonalStewardQuotaView:
    return SeasonalStewardQuotaView(
        code=item.code,
        name=item.name,
        score=format(item.score, ".2f"),
        expires_at=str(item.expires_at),
        feature_name=truncate(item.feature_name, 80),
        source=item.source,
        freshness_hours=str(item.freshness_hours),
        accuracy_text=format(item.accuracy, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_steward_quota_views(items: list[SeasonalStewardQuota]) -> list[SeasonalStewardQuotaView]:
    views: list[SeasonalStewardQuotaView] = []
    for item in items:
        views.append(to_seasonal_steward_quota_view(item))
    return views


def sum_seasonal_steward_quota_view(view: SeasonalStewardQuotaView) -> float:
    parsed_score = float(view.score)
    parsed_expires_at = int(view.expires_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_score + float(parsed_expires_at) + float(parsed_freshness_hours)


@dataclass
class SeasonalStewardQuotaReport:
    """Totals of seasonal steward quotas by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_seasonal_steward_quota_report(
    title: str,
    items: list[SeasonalStewardQuota],
    clock: Clock,
) -> SeasonalStewardQuotaReport:
    groups: dict[str, list[SeasonalStewardQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalStewardQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return SeasonalStewardQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalStewardQuotaManager:
    """Moves seasonal steward quotas through their life cycle and keeps a journal of what it did."""

    store: SeasonalStewardQuotaStore
    validator: SeasonalStewardQuotaValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalStewardQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalStewardQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalStewardQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward quota {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_steward_quota_manager(
    store: SeasonalStewardQuotaStore,
    clock: Clock,
) -> SeasonalStewardQuotaManager:
    return SeasonalStewardQuotaManager(
        store=store,
        validator=default_seasonal_steward_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_steward_quota_engine(),
    )


def classify_seasonal_steward_quota(score: float) -> str:
    """Names the band a seasonal steward quota score falls in."""
    if score < 15.5:
        return "elevated"
    if score < 18.3:
        return "ok"
    if score < 56.5:
        return "medium"
    return "watch"


def seasonal_steward_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_domain_milestones_for_quota(items: list[TieredDomainMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_seasonal_steward_quotas_from_milestone(items: list[TieredDomainMilestone]) -> list[SeasonalStewardQuota]:
    out: list[SeasonalStewardQuota] = []
    for item in items:
        derived = new_seasonal_steward_quota(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_seasonal_steward_quota(item: SeasonalStewardQuota) -> float:
    return tiered_domain_milestone_weight(7, True)
