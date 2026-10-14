"""Deployment profiles: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentProfileStatus(StrEnum):
    """Where a deployment profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeploymentProfile:
    """One deployment profile, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    amount: float
    budget: float
    category: str
    status: DeploymentProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeploymentProfileStatus) -> bool:
        match self.status:
            case DeploymentProfileStatus.DRAFT:
                match next_:
                    case DeploymentProfileStatus.ACTIVE | DeploymentProfileStatus.CLOSED:
                        return True
                return False
            case DeploymentProfileStatus.PENDING:
                match next_:
                    case DeploymentProfileStatus.ACTIVE | DeploymentProfileStatus.SUSPENDED:
                        return True
                return False
            case DeploymentProfileStatus.ACTIVE:
                match next_:
                    case DeploymentProfileStatus.SUSPENDED | DeploymentProfileStatus.CLOSED:
                        return True
                return False
            case DeploymentProfileStatus.SUSPENDED:
                match next_:
                    case DeploymentProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(self.amount * self.budget, 2)

    def copy(self) -> DeploymentProfile:
        return DeploymentProfile(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            amount=self.amount,
            budget=self.budget,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_deployment_profile(code: str, title: str) -> DeploymentProfile:
    """Starts a deployment profile in status draft."""
    return DeploymentProfile(
        code=code,
        title=title,
        duration_minutes=0,
        amount=0.0,
        budget=0.0,
        category="",
        status=DeploymentProfileStatus.DRAFT,
    )


class DeploymentProfileStore(Protocol):
    """Keeps deployment profiles by code."""

    def find(self, code: str) -> DeploymentProfile | None: ...

    def save(self, item: DeploymentProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentProfile]: ...


@dataclass
class MemoryDeploymentProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentProfile]
    order: list[str]

    def find(self, code: str) -> DeploymentProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentProfile) -> None:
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

    def list(self) -> list[DeploymentProfile]:
        out: list[DeploymentProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_profile_store() -> DeploymentProfileStore:
    return MemoryDeploymentProfileStore(items={}, order=[])


@dataclass
class CachedDeploymentProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentProfileStore
    entries: dict[str, DeploymentProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentProfile]:
        return self.inner.list()


def new_cached_deployment_profile_store(
    inner: MemoryDeploymentProfileStore,
    ttl: int,
    clock: Clock,
) -> DeploymentProfileStore:
    return CachedDeploymentProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentProfileQuery:
    """Selects deployment profiles. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentProfile) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentProfile]) -> list[DeploymentProfile]:
        matched: list[DeploymentProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_profiles(
    store: DeploymentProfileStore,
    query: DeploymentProfileQuery,
) -> list[DeploymentProfile]:
    return query.apply(store.list())


class DeploymentProfileAdjuster(Protocol):
    """One step of the deployment profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentProfile, value: float) -> float: ...


@dataclass
class CapDeploymentProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDeploymentProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryDeploymentProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: DeploymentProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDeploymentProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeploymentProfileEngine:
    """Runs the deployment profile steps in order and keeps a trace of each."""

    steps: list[DeploymentProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeploymentProfile) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_deployment_profile_engine() -> DeploymentProfileEngine:
    return DeploymentProfileEngine(
        steps=[CapDeploymentProfileAdjuster(cap=29821.0), TieredDeploymentProfileAdjuster(bounds=[2215.0, 4893.0], rates=[0.84, 0.87]), CategoryDeploymentProfileAdjuster(factors={"east": 1.06}), MinimumDeploymentProfileAdjuster(minimum=34.6)],
        trace=[],
        floor=4.9,
        ceiling=54125.5,
    )


@dataclass
class DeploymentProfileView:
    """How screens and exports show a deployment profile."""

    code: str
    title: str
    duration_minutes: str
    amount_text: str
    budget: str
    category: str
    status_label: str


def to_deployment_profile_view(item: DeploymentProfile) -> DeploymentProfileView:
    return DeploymentProfileView(
        code=item.code,
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        amount_text=format(item.amount, ".2f"),
        budget=format(item.budget, ".2f"),
        category=truncate(item.category, 80),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_profile_views(items: list[DeploymentProfile]) -> list[DeploymentProfileView]:
    views: list[DeploymentProfileView] = []
    for item in items:
        views.append(to_deployment_profile_view(item))
    return views


def sum_deployment_profile_view(view: DeploymentProfileView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_amount = float(view.amount_text)
    parsed_budget = float(view.budget)
    return float(parsed_duration_minutes) + parsed_amount + parsed_budget


@dataclass
class DeploymentProfileReport:
    """Totals of deployment profiles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_deployment_profile_report(
    title: str,
    items: list[DeploymentProfile],
    clock: Clock,
) -> DeploymentProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return DeploymentProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_deployment_profile_code(code: str) -> str:
    """Puts a deployment profile code in its canonical DP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DP-"):
        return clean
    return f"DP-{clean.replace(' ', '-')}"


def deployment_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31368.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31368.0:
            break
        spent += amount
        accepted += 1
    return accepted
