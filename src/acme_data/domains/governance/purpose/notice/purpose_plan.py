"""Purpose plans: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PurposePlanStatus(StrEnum):
    """Where a purpose plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PurposePlan:
    """A purpose plan. Its code is unique within a tenant."""

    code: str
    label: str
    watermark: int
    locale: str
    score: float
    name: str
    attributes: dict[str, str]
    phone: str
    ratio: float
    timezone: str
    status: PurposePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposePlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PurposePlanStatus) -> bool:
        match self.status:
            case PurposePlanStatus.DRAFT:
                return next_ == PurposePlanStatus.CLOSED
            case PurposePlanStatus.PENDING:
                match next_:
                    case PurposePlanStatus.ACTIVE | PurposePlanStatus.SUSPENDED:
                        return True
                return False
            case PurposePlanStatus.ACTIVE:
                match next_:
                    case PurposePlanStatus.SUSPENDED:
                        return True
                return False
            case PurposePlanStatus.SUSPENDED:
                return next_ == PurposePlanStatus.CLOSED
        return False

    def move_to(self, next_: PurposePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.score - self.ratio, 2)

    def copy(self) -> PurposePlan:
        return PurposePlan(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            locale=self.locale,
            score=self.score,
            name=self.name,
            attributes=self.attributes,
            phone=self.phone,
            ratio=self.ratio,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_purpose_plan(code: str, label: str) -> PurposePlan:
    """Starts a purpose plan in status draft."""
    return PurposePlan(
        code=code,
        label=label,
        watermark=0,
        locale="",
        score=0.0,
        name="",
        attributes={},
        phone="",
        ratio=0.0,
        timezone="",
        status=PurposePlanStatus.DRAFT,
    )


class PurposePlanStore(Protocol):
    """Keeps purpose plans by code."""

    def find(self, code: str) -> PurposePlan | None: ...

    def save(self, item: PurposePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposePlan]: ...


@dataclass
class MemoryPurposePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposePlan]
    order: list[str]

    def find(self, code: str) -> PurposePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposePlan) -> None:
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

    def list(self) -> list[PurposePlan]:
        out: list[PurposePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_plan_store() -> PurposePlanStore:
    return MemoryPurposePlanStore(items={}, order=[])


@dataclass
class CachedPurposePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposePlanStore
    entries: dict[str, PurposePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposePlan]:
        return self.inner.list()


def new_cached_purpose_plan_store(inner: MemoryPurposePlanStore, ttl: int, clock: Clock) -> PurposePlanStore:
    return CachedPurposePlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposePlanQuery:
    """Selects purpose plans. Empty fields match all."""

    locale: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposePlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposePlan]) -> list[PurposePlan]:
        matched: list[PurposePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_plans(store: PurposePlanStore, query: PurposePlanQuery) -> list[PurposePlan]:
    return query.apply(store.list())


@dataclass
class PurposePlanView:
    """How screens and exports show a purpose plan."""

    code: str
    label: str
    watermark: str
    locale: str
    score: str
    name_text: str
    phone_text: str
    ratio: str
    timezone_text: str
    status_label: str


def to_purpose_plan_view(item: PurposePlan) -> PurposePlanView:
    return PurposePlanView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 80),
        watermark=str(item.watermark),
        locale=truncate(item.locale, 80),
        score=format(item.score, ".2f"),
        name_text=item.name,
        phone_text=truncate(item.phone, 80),
        ratio=format(item.ratio, ".2f"),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_purpose_plan_views(items: list[PurposePlan]) -> list[PurposePlanView]:
    views: list[PurposePlanView] = []
    for item in items:
        views.append(to_purpose_plan_view(item))
    return views


def sum_purpose_plan_view(view: PurposePlanView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_score = float(view.score)
    parsed_ratio = float(view.ratio)
    return float(parsed_watermark) + parsed_score + parsed_ratio


def normalize_purpose_plan_code(code: str) -> str:
    """Puts a purpose plan code in its canonical PP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PP-"):
        return clean
    return f"PP-{clean.replace(' ', '-')}"


def probe_purpose_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def purpose_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22931.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22931.0:
            break
        spent += amount
        accepted += 1
    return accepted
