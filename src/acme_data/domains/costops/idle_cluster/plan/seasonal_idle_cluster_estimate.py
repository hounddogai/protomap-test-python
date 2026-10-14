"""Seasonal idle cluster estimates: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.tier.legacy_idle_cluster_ledger import LegacyIdleClusterLedger
from acme_data.domains.costops.idle_cluster.tier.weighted_idle_cluster_notice import (
    classify_weighted_idle_cluster_notice,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class SeasonalIdleClusterEstimateStatus(StrEnum):
    """Where a seasonal idle cluster estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalIdleClusterEstimate:
    """One seasonal idle cluster estimate, with what the planners need to act on it."""

    code: str
    label: str
    watermark: int
    ratio: float
    starts_at: int
    owner_team: str
    status: SeasonalIdleClusterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalIdleClusterEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalIdleClusterEstimateStatus) -> bool:
        match self.status:
            case SeasonalIdleClusterEstimateStatus.PROPOSED:
                match next_:
                    case SeasonalIdleClusterEstimateStatus.APPROVED | SeasonalIdleClusterEstimateStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalIdleClusterEstimateStatus.APPROVED:
                return next_ == SeasonalIdleClusterEstimateStatus.REJECTED or next_ == SeasonalIdleClusterEstimateStatus.WITHDRAWN
            case SeasonalIdleClusterEstimateStatus.REJECTED:
                return next_ == SeasonalIdleClusterEstimateStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalIdleClusterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal idle cluster estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal idle cluster estimate'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.starts_at) * float(self.watermark), 2)

    def copy(self) -> SeasonalIdleClusterEstimate:
        return SeasonalIdleClusterEstimate(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            ratio=self.ratio,
            starts_at=self.starts_at,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_idle_cluster_estimate(code: str, label: str) -> SeasonalIdleClusterEstimate:
    """Starts a seasonal idle cluster estimate in status proposed."""
    return SeasonalIdleClusterEstimate(
        code=code,
        label=label,
        watermark=0,
        ratio=0.0,
        starts_at=0,
        owner_team="",
        status=SeasonalIdleClusterEstimateStatus.PROPOSED,
    )


class SeasonalIdleClusterEstimateRule(Protocol):
    """A rule a seasonal idle cluster estimate must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalIdleClusterEstimate) -> list[str]: ...


@dataclass
class SeasonalIdleClusterEstimateStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalIdleClusterEstimate) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalIdleClusterEstimateRequiredOwnerTeamRule:
    message: str

    def check(self, item: SeasonalIdleClusterEstimate) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIdleClusterEstimateCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalIdleClusterEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalIdleClusterEstimateLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalIdleClusterEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalIdleClusterEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalIdleClusterEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class SeasonalIdleClusterEstimateValidator:
    """Runs every rule of a seasonal idle cluster estimate."""

    rules: list[SeasonalIdleClusterEstimateRule]

    def validate(self, item: SeasonalIdleClusterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalIdleClusterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalIdleClusterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_idle_cluster_estimate_validator() -> SeasonalIdleClusterEstimateValidator:
    return SeasonalIdleClusterEstimateValidator(
        rules=[SeasonalIdleClusterEstimateStartsAtRangeRule(min=16, max=80), SeasonalIdleClusterEstimateRequiredOwnerTeamRule(message="seasonal idle cluster estimate needs this field"), SeasonalIdleClusterEstimateCodePrefixRule(prefix="OPS"), SeasonalIdleClusterEstimateLabelLengthRule(max_length=1000), SeasonalIdleClusterEstimateAllowedCodeRule(allowed=["seasonal", "legacy"])],
    )


class SeasonalIdleClusterEstimateStore(Protocol):
    """Keeps seasonal idle cluster estimates by code."""

    def find(self, code: str) -> SeasonalIdleClusterEstimate | None: ...

    def save(self, item: SeasonalIdleClusterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalIdleClusterEstimate]: ...


@dataclass
class MemorySeasonalIdleClusterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalIdleClusterEstimate]
    order: list[str]

    def find(self, code: str) -> SeasonalIdleClusterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalIdleClusterEstimate) -> None:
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

    def list(self) -> list[SeasonalIdleClusterEstimate]:
        out: list[SeasonalIdleClusterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_idle_cluster_estimate_store() -> SeasonalIdleClusterEstimateStore:
    return MemorySeasonalIdleClusterEstimateStore(items={}, order=[])


@dataclass
class CachedSeasonalIdleClusterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalIdleClusterEstimateStore
    entries: dict[str, SeasonalIdleClusterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalIdleClusterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalIdleClusterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalIdleClusterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalIdleClusterEstimate]:
        return self.inner.list()


def new_cached_seasonal_idle_cluster_estimate_store(
    inner: MemorySeasonalIdleClusterEstimateStore,
    ttl: int,
    clock: Clock,
) -> SeasonalIdleClusterEstimateStore:
    return CachedSeasonalIdleClusterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalIdleClusterEstimateQuery:
    """Selects seasonal idle cluster estimates. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalIdleClusterEstimate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalIdleClusterEstimate]) -> list[SeasonalIdleClusterEstimate]:
        matched: list[SeasonalIdleClusterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_idle_cluster_estimates(
    store: SeasonalIdleClusterEstimateStore,
    query: SeasonalIdleClusterEstimateQuery,
) -> list[SeasonalIdleClusterEstimate]:
    return query.apply(store.list())


@dataclass
class SeasonalIdleClusterEstimateView:
    """How screens and exports show a seasonal idle cluster estimate."""

    code: str
    label: str
    watermark: str
    ratio: str
    starts_at: str
    owner_team: str
    status_label: str


def to_seasonal_idle_cluster_estimate_view(item: SeasonalIdleClusterEstimate) -> SeasonalIdleClusterEstimateView:
    return SeasonalIdleClusterEstimateView(
        code=item.code,
        label=item.label,
        watermark=str(item.watermark),
        ratio=format(item.ratio, ".2f"),
        starts_at=str(item.starts_at),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_idle_cluster_estimate_views(
    items: list[SeasonalIdleClusterEstimate],
) -> list[SeasonalIdleClusterEstimateView]:
    views: list[SeasonalIdleClusterEstimateView] = []
    for item in items:
        views.append(to_seasonal_idle_cluster_estimate_view(item))
    return views


def sum_seasonal_idle_cluster_estimate_view(view: SeasonalIdleClusterEstimateView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_ratio = float(view.ratio)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_watermark) + parsed_ratio + float(parsed_starts_at)


@dataclass
class SeasonalIdleClusterEstimateService:
    """Moves seasonal idle cluster estimates through their life cycle and keeps a journal of what it did."""

    store: SeasonalIdleClusterEstimateStore
    validator: SeasonalIdleClusterEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal idle cluster estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalIdleClusterEstimateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal idle cluster estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalIdleClusterEstimateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_idle_cluster_estimate_service(
    store: SeasonalIdleClusterEstimateStore,
    clock: Clock,
) -> SeasonalIdleClusterEstimateService:
    return SeasonalIdleClusterEstimateService(
        store=store,
        validator=default_seasonal_idle_cluster_estimate_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_idle_cluster_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_idle_cluster_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_seasonal_idle_cluster_estimate(score: float) -> str:
    """Names the band a seasonal idle cluster estimate score falls in."""
    if score < 61.7:
        return "minimal"
    if score < 64.5:
        return "high"
    if score < 77.7:
        return "ok"
    return "elevated"


def summarize_legacy_idle_cluster_ledgers_for_estimate(items: list[LegacyIdleClusterLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_idle_cluster_estimates_from_ledger(
    items: list[LegacyIdleClusterLedger],
) -> list[SeasonalIdleClusterEstimate]:
    out: list[SeasonalIdleClusterEstimate] = []
    for item in items:
        derived = new_seasonal_idle_cluster_estimate(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_seasonal_idle_cluster_estimate(item: SeasonalIdleClusterEstimate) -> str:
    return classify_weighted_idle_cluster_notice(item.projected_load())
