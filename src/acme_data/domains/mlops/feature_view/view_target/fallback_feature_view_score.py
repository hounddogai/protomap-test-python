"""Fallback feature view scores: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_target.pending_deployment_template import (
    pending_deployment_template_weight,
)
from acme_data.domains.mlops.deployment.deployment_target.primary_deployment_target import PrimaryDeploymentTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackFeatureViewScoreStatus(StrEnum):
    """Where a fallback feature view score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackFeatureViewScore:
    """The record of a fallback feature view score and its current status."""

    code: str
    name: str
    rate: float
    quantity: int
    updated_at: int
    title: str
    approved: bool
    version: int
    freshness_hours: int
    owner_team: str
    status: FallbackFeatureViewScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackFeatureViewScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackFeatureViewScoreStatus) -> bool:
        match self.status:
            case FallbackFeatureViewScoreStatus.PROPOSED:
                return next_ == FallbackFeatureViewScoreStatus.REJECTED or next_ == FallbackFeatureViewScoreStatus.WITHDRAWN
            case FallbackFeatureViewScoreStatus.APPROVED:
                return next_ == FallbackFeatureViewScoreStatus.REJECTED
            case FallbackFeatureViewScoreStatus.REJECTED:
                return next_ == FallbackFeatureViewScoreStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackFeatureViewScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback feature view score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(float(self.quantity) + float(self.freshness_hours), 2)

    def copy(self) -> FallbackFeatureViewScore:
        return FallbackFeatureViewScore(
            code=self.code,
            name=self.name,
            rate=self.rate,
            quantity=self.quantity,
            updated_at=self.updated_at,
            title=self.title,
            approved=self.approved,
            version=self.version,
            freshness_hours=self.freshness_hours,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_feature_view_score(code: str, name: str) -> FallbackFeatureViewScore:
    """Starts a fallback feature view score in status proposed."""
    return FallbackFeatureViewScore(
        code=code,
        name=name,
        rate=0.0,
        quantity=0,
        updated_at=0,
        title="",
        approved=False,
        version=0,
        freshness_hours=0,
        owner_team="",
        status=FallbackFeatureViewScoreStatus.PROPOSED,
    )


class FallbackFeatureViewScoreRule(Protocol):
    """A rule a fallback feature view score must pass. Check returns its problems, or none."""

    def check(self, item: FallbackFeatureViewScore) -> list[str]: ...


@dataclass
class FallbackFeatureViewScoreVersionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackFeatureViewScore) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class FallbackFeatureViewScoreUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackFeatureViewScore) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackFeatureViewScoreApprovedGuardRule:
    limit: float

    def check(self, item: FallbackFeatureViewScore) -> list[str]:
        if item.approved and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while approved"]
        return []


@dataclass
class FallbackFeatureViewScoreValidator:
    """Runs every rule of a fallback feature view score."""

    rules: list[FallbackFeatureViewScoreRule]

    def validate(self, item: FallbackFeatureViewScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackFeatureViewScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackFeatureViewScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_feature_view_score_validator() -> FallbackFeatureViewScoreValidator:
    return FallbackFeatureViewScoreValidator(
        rules=[FallbackFeatureViewScoreVersionRangeRule(min=120, max=255), FallbackFeatureViewScoreUpdatedAtRangeRule(min=64, max=120), FallbackFeatureViewScoreApprovedGuardRule(limit=8.5)],
    )


class FallbackFeatureViewScoreStore(Protocol):
    """Keeps fallback feature view scores by code."""

    def find(self, code: str) -> FallbackFeatureViewScore | None: ...

    def save(self, item: FallbackFeatureViewScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackFeatureViewScore]: ...


@dataclass
class MemoryFallbackFeatureViewScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackFeatureViewScore]
    order: list[str]

    def find(self, code: str) -> FallbackFeatureViewScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackFeatureViewScore) -> None:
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

    def list(self) -> list[FallbackFeatureViewScore]:
        out: list[FallbackFeatureViewScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_feature_view_score_store() -> FallbackFeatureViewScoreStore:
    return MemoryFallbackFeatureViewScoreStore(items={}, order=[])


@dataclass
class CachedFallbackFeatureViewScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackFeatureViewScoreStore
    entries: dict[str, FallbackFeatureViewScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackFeatureViewScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackFeatureViewScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackFeatureViewScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackFeatureViewScore]:
        return self.inner.list()


def new_cached_fallback_feature_view_score_store(
    inner: MemoryFallbackFeatureViewScoreStore,
    ttl: int,
    clock: Clock,
) -> FallbackFeatureViewScoreStore:
    return CachedFallbackFeatureViewScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackFeatureViewScoreQuery:
    """Selects fallback feature view scores. Empty fields match all."""

    owner_team: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackFeatureViewScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackFeatureViewScore]) -> list[FallbackFeatureViewScore]:
        matched: list[FallbackFeatureViewScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_feature_view_scores(
    store: FallbackFeatureViewScoreStore,
    query: FallbackFeatureViewScoreQuery,
) -> list[FallbackFeatureViewScore]:
    return query.apply(store.list())


class FallbackFeatureViewScoreModifier(Protocol):
    """One step of the fallback feature view score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackFeatureViewScore, value: float) -> float: ...


@dataclass
class OwnerTeamFallbackFeatureViewScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: FallbackFeatureViewScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackFeatureViewScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackFeatureViewScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackFeatureViewScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackFeatureViewScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackFeatureViewScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackFeatureViewScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackFeatureViewScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackFeatureViewScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackFeatureViewScoreEngine:
    """Runs the fallback feature view score steps in order and keeps a trace of each."""

    steps: list[FallbackFeatureViewScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackFeatureViewScore) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[FallbackFeatureViewScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_feature_view_score_engine(flags: Registry) -> FallbackFeatureViewScoreEngine:
    return FallbackFeatureViewScoreEngine(
        steps=[OwnerTeamFallbackFeatureViewScoreAdjuster(factors={"south": 0.86}), TieredFallbackFeatureViewScoreAdjuster(bounds=[214.0, 9748.0], rates=[1.12, 1.17]), RoundingFallbackFeatureViewScoreAdjuster(step=0.1), MinimumFallbackFeatureViewScoreAdjuster(minimum=14.5), FlaggedFallbackFeatureViewScoreAdjuster(flags=flags, flag="fallback-feature-view-score-global", percent=-3.9)],
        trace=[],
        floor=1.5,
        ceiling=70066.7,
    )


@dataclass
class FallbackFeatureViewScoreView:
    """How screens and exports show a fallback feature view score."""

    code: str
    name_text: str
    rate_text: str
    quantity: str
    updated_at: str
    title: str
    approved: str
    version_text: str
    freshness_hours: str
    owner_team: str
    status_label: str


def to_fallback_feature_view_score_view(item: FallbackFeatureViewScore) -> FallbackFeatureViewScoreView:
    return FallbackFeatureViewScoreView(
        code=item.code,
        name_text=item.name,
        rate_text=format(item.rate, ".2f"),
        quantity=str(item.quantity),
        updated_at=str(item.updated_at),
        title=truncate(item.title, 64),
        approved=f"{item.approved}",
        version_text=str(item.version),
        freshness_hours=str(item.freshness_hours),
        owner_team=truncate(item.owner_team, 40),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_feature_view_score_views(
    items: list[FallbackFeatureViewScore],
) -> list[FallbackFeatureViewScoreView]:
    views: list[FallbackFeatureViewScoreView] = []
    for item in items:
        views.append(to_fallback_feature_view_score_view(item))
    return views


def sum_fallback_feature_view_score_view(view: FallbackFeatureViewScoreView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_quantity = int(view.quantity)
    parsed_updated_at = int(view.updated_at)
    return parsed_rate + float(parsed_quantity) + float(parsed_updated_at)


@dataclass
class FallbackFeatureViewScoreCoordinator:
    """Moves fallback feature view scores through their life cycle and keeps a journal of what it did."""

    store: FallbackFeatureViewScoreStore
    validator: FallbackFeatureViewScoreValidator
    clock: Clock
    journal: list[str]
    engine: FallbackFeatureViewScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback feature view score {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackFeatureViewScoreStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback feature view score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackFeatureViewScoreStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback feature view score {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_feature_view_score_coordinator(
    store: FallbackFeatureViewScoreStore,
    clock: Clock,
    flags: Registry,
) -> FallbackFeatureViewScoreCoordinator:
    return FallbackFeatureViewScoreCoordinator(
        store=store,
        validator=default_fallback_feature_view_score_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_feature_view_score_engine(flags),
    )


def fallback_feature_view_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def fallback_feature_view_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_fallback_feature_view_score_code(code: str) -> str:
    """Puts a fallback feature view score code in its canonical FFVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FFVS-"):
        return clean
    return f"FFVS-{clean.replace(' ', '-')}"


def summarize_primary_deployment_targets_for_score(items: list[PrimaryDeploymentTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_fallback_feature_view_scores_from_target(
    items: list[PrimaryDeploymentTarget],
) -> list[FallbackFeatureViewScore]:
    out: list[FallbackFeatureViewScore] = []
    for item in items:
        derived = new_fallback_feature_view_score(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_fallback_feature_view_score(item: FallbackFeatureViewScore) -> float:
    return pending_deployment_template_weight(7, True)
