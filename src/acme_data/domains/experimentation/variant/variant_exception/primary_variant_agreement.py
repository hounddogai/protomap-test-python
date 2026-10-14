"""Primary variant agreements: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.bundle.regional_metric_estimate import regional_metric_estimate_bucket
from acme_data.domains.experimentation.metric.bundle.strict_metric_profile import StrictMetricProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryVariantAgreementStatus(StrEnum):
    """Where a primary variant agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryVariantAgreement:
    """A primary variant agreement as the variant team keeps it."""

    code: str
    label: str
    owner_team: str
    job_id: str
    category: str
    amount: float
    visible: bool
    unit: str
    locale: str
    status: PrimaryVariantAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryVariantAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryVariantAgreementStatus) -> bool:
        match self.status:
            case PrimaryVariantAgreementStatus.DRAFT:
                match next_:
                    case PrimaryVariantAgreementStatus.ACTIVE:
                        return True
                return False
            case PrimaryVariantAgreementStatus.PENDING:
                return next_ == PrimaryVariantAgreementStatus.CLOSED
            case PrimaryVariantAgreementStatus.ACTIVE:
                return next_ == PrimaryVariantAgreementStatus.SUSPENDED
            case PrimaryVariantAgreementStatus.SUSPENDED:
                return next_ == PrimaryVariantAgreementStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryVariantAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary variant agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> PrimaryVariantAgreement:
        return PrimaryVariantAgreement(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            job_id=self.job_id,
            category=self.category,
            amount=self.amount,
            visible=self.visible,
            unit=self.unit,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_variant_agreement(code: str, label: str) -> PrimaryVariantAgreement:
    """Starts a primary variant agreement in status draft."""
    return PrimaryVariantAgreement(
        code=code,
        label=label,
        owner_team="",
        job_id="",
        category="",
        amount=0.0,
        visible=False,
        unit="",
        locale="",
        status=PrimaryVariantAgreementStatus.DRAFT,
    )


class PrimaryVariantAgreementStore(Protocol):
    """Keeps primary variant agreements by code."""

    def find(self, code: str) -> PrimaryVariantAgreement | None: ...

    def save(self, item: PrimaryVariantAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryVariantAgreement]: ...


@dataclass
class MemoryPrimaryVariantAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryVariantAgreement]
    order: list[str]

    def find(self, code: str) -> PrimaryVariantAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryVariantAgreement) -> None:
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

    def list(self) -> list[PrimaryVariantAgreement]:
        out: list[PrimaryVariantAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_variant_agreement_store() -> PrimaryVariantAgreementStore:
    return MemoryPrimaryVariantAgreementStore(items={}, order=[])


@dataclass
class CachedPrimaryVariantAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryVariantAgreementStore
    entries: dict[str, PrimaryVariantAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryVariantAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryVariantAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryVariantAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryVariantAgreement]:
        return self.inner.list()


def new_cached_primary_variant_agreement_store(
    inner: MemoryPrimaryVariantAgreementStore,
    ttl: int,
    clock: Clock,
) -> PrimaryVariantAgreementStore:
    return CachedPrimaryVariantAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryVariantAgreementQuery:
    """Selects primary variant agreements. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryVariantAgreement) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryVariantAgreement]) -> list[PrimaryVariantAgreement]:
        matched: list[PrimaryVariantAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_variant_agreements(
    store: PrimaryVariantAgreementStore,
    query: PrimaryVariantAgreementQuery,
) -> list[PrimaryVariantAgreement]:
    return query.apply(store.list())


@dataclass
class PrimaryVariantAgreementView:
    """How screens and exports show a primary variant agreement."""

    code: str
    label: str
    owner_team: str
    job_id: str
    category_text: str
    amount: str
    visible: str
    unit: str
    locale: str
    status_label: str


def to_primary_variant_agreement_view(item: PrimaryVariantAgreement) -> PrimaryVariantAgreementView:
    return PrimaryVariantAgreementView(
        code=item.code,
        label=item.label,
        owner_team=item.owner_team,
        job_id=truncate(item.job_id, 40),
        category_text=item.category,
        amount=format(item.amount, ".2f"),
        visible=f"{item.visible}",
        unit=item.unit,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_primary_variant_agreement_views(items: list[PrimaryVariantAgreement]) -> list[PrimaryVariantAgreementView]:
    views: list[PrimaryVariantAgreementView] = []
    for item in items:
        views.append(to_primary_variant_agreement_view(item))
    return views


def sum_primary_variant_agreement_view(view: PrimaryVariantAgreementView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def primary_variant_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_primary_variant_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-variant-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_variant_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85279.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85279.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_metric_profiles_for_agreement(items: list[StrictMetricProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_variant_agreements_from_profile(
    items: list[StrictMetricProfile],
) -> list[PrimaryVariantAgreement]:
    out: list[PrimaryVariantAgreement] = []
    for item in items:
        derived = new_primary_variant_agreement(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_primary_variant_agreement(item: PrimaryVariantAgreement) -> str:
    return regional_metric_estimate_bucket(item.measured_value())
