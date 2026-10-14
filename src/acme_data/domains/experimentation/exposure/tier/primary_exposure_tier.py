"""Primary exposure tiers: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.window.analysis_batch import AnalysisBatch
from acme_data.domains.experimentation.analysis.window.analysis_window import analysis_window_weight
from acme_data.domains.experimentation.metric.cycle.metric_cycle import MetricCycle, metric_cycle_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryExposureTierStatus(StrEnum):
    """Where a primary exposure tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryExposureTier:
    """A primary exposure tier. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    contact_email: str
    ceiling: float
    visible: bool
    expires_at: int
    dataset_id: str
    status: PrimaryExposureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExposureTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExposureTierStatus) -> bool:
        match self.status:
            case PrimaryExposureTierStatus.NEW:
                match next_:
                    case PrimaryExposureTierStatus.RUNNING | PrimaryExposureTierStatus.DONE:
                        return True
                return False
            case PrimaryExposureTierStatus.QUEUED:
                return next_ == PrimaryExposureTierStatus.RUNNING or next_ == PrimaryExposureTierStatus.FAILED
            case PrimaryExposureTierStatus.RUNNING:
                match next_:
                    case PrimaryExposureTierStatus.DONE | PrimaryExposureTierStatus.FAILED:
                        return True
                return False
            case PrimaryExposureTierStatus.DONE:
                match next_:
                    case PrimaryExposureTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExposureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary exposure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'primary exposure tier'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.limit) * float(self.expires_at), 2)

    def copy(self) -> PrimaryExposureTier:
        return PrimaryExposureTier(
            code=self.code,
            name=self.name,
            limit=self.limit,
            contact_email=self.contact_email,
            ceiling=self.ceiling,
            visible=self.visible,
            expires_at=self.expires_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_exposure_tier(code: str, name: str) -> PrimaryExposureTier:
    """Starts a primary exposure tier in status new."""
    return PrimaryExposureTier(
        code=code,
        name=name,
        limit=0,
        contact_email="",
        ceiling=0.0,
        visible=False,
        expires_at=0,
        dataset_id="",
        status=PrimaryExposureTierStatus.NEW,
    )


class PrimaryExposureTierRule(Protocol):
    """A rule a primary exposure tier must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExposureTier) -> list[str]: ...


@dataclass
class PrimaryExposureTierAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: PrimaryExposureTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is below minimum"]
        return []


@dataclass
class PrimaryExposureTierRequiredNameRule:
    message: str

    def check(self, item: PrimaryExposureTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExposureTierCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryExposureTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExposureTierLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryExposureTier) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryExposureTierValidator:
    """Runs every rule of a primary exposure tier."""

    rules: list[PrimaryExposureTierRule]

    def validate(self, item: PrimaryExposureTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryExposureTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExposureTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_exposure_tier_validator() -> PrimaryExposureTierValidator:
    return PrimaryExposureTierValidator(
        rules=[PrimaryExposureTierAllowedContactEmailRule(allowed=[]), PrimaryExposureTierRequiredNameRule(message="primary exposure tier needs a value"), PrimaryExposureTierCodeLengthRule(max_length=16), PrimaryExposureTierLimitRangeRule(min=16, max=32)],
    )


class PrimaryExposureTierStore(Protocol):
    """Keeps primary exposure tiers by code."""

    def find(self, code: str) -> PrimaryExposureTier | None: ...

    def save(self, item: PrimaryExposureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExposureTier]: ...


@dataclass
class MemoryPrimaryExposureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExposureTier]
    order: list[str]

    def find(self, code: str) -> PrimaryExposureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExposureTier) -> None:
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

    def list(self) -> list[PrimaryExposureTier]:
        out: list[PrimaryExposureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_exposure_tier_store() -> PrimaryExposureTierStore:
    return MemoryPrimaryExposureTierStore(items={}, order=[])


@dataclass
class CachedPrimaryExposureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExposureTierStore
    entries: dict[str, PrimaryExposureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExposureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExposureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExposureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExposureTier]:
        return self.inner.list()


def new_cached_primary_exposure_tier_store(
    inner: MemoryPrimaryExposureTierStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExposureTierStore:
    return CachedPrimaryExposureTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExposureTierQuery:
    """Selects primary exposure tiers. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExposureTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExposureTier]) -> list[PrimaryExposureTier]:
        matched: list[PrimaryExposureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_exposure_tiers(
    store: PrimaryExposureTierStore,
    query: PrimaryExposureTierQuery,
) -> list[PrimaryExposureTier]:
    return query.apply(store.list())


@dataclass
class PrimaryExposureTierView:
    """How screens and exports show a primary exposure tier."""

    code: str
    name_text: str
    limit: str
    contact_email: str
    ceiling_text: str
    visible_text: str
    expires_at: str
    dataset_id_text: str
    status_label: str


def to_primary_exposure_tier_view(item: PrimaryExposureTier) -> PrimaryExposureTierView:
    return PrimaryExposureTierView(
        code=item.code,
        name_text=item.name,
        limit=str(item.limit),
        contact_email=item.contact_email,
        ceiling_text=format(item.ceiling, ".2f"),
        visible_text=f"{item.visible}",
        expires_at=str(item.expires_at),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_primary_exposure_tier_views(items: list[PrimaryExposureTier]) -> list[PrimaryExposureTierView]:
    views: list[PrimaryExposureTierView] = []
    for item in items:
        views.append(to_primary_exposure_tier_view(item))
    return views


def sum_primary_exposure_tier_view(view: PrimaryExposureTierView) -> float:
    parsed_limit = int(view.limit)
    parsed_ceiling = float(view.ceiling_text)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_limit) + parsed_ceiling + float(parsed_expires_at)


def primary_exposure_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81552.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81552.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_exposure_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-exposure-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_exposure_tier_code(code: str) -> str:
    """Puts a primary exposure tier code in its canonical PET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PET-"):
        return clean
    return f"PET-{clean.replace(' ', '-')}"


def summarize_analysis_batches_for_tier(items: list[AnalysisBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_primary_exposure_tiers_from_batch(items: list[AnalysisBatch]) -> list[PrimaryExposureTier]:
    out: list[PrimaryExposureTier] = []
    for item in items:
        derived = new_primary_exposure_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_primary_exposure_tier(item: PrimaryExposureTier) -> float:
    return analysis_window_weight(2, True)


def summarize_metric_cycles_for_tier(items: list[MetricCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_primary_exposure_tiers_from_cycle(items: list[MetricCycle]) -> list[PrimaryExposureTier]:
    out: list[PrimaryExposureTier] = []
    for item in items:
        derived = new_primary_exposure_tier(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_primary_exposure_tier(item: PrimaryExposureTier) -> str:
    return metric_cycle_bucket(item.weighted_load())
