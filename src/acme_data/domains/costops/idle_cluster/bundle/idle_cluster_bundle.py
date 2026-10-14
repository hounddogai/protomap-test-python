"""Idle cluster bundles: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.claim.budget_claim import budget_claim_weight
from acme_data.domains.costops.budget.claim.budget_notice import BudgetNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class IdleClusterBundleStatus(StrEnum):
    """Where a idle cluster bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IdleClusterBundle:
    """A idle cluster bundle as the idle cluster team keeps it."""

    code: str
    label: str
    partition: str
    name: str
    job_id: str
    quantity: int
    limit: int
    segment: str
    status: IdleClusterBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterBundleStatus) -> bool:
        match self.status:
            case IdleClusterBundleStatus.CREATED:
                match next_:
                    case IdleClusterBundleStatus.PUBLISHED:
                        return True
                return False
            case IdleClusterBundleStatus.VALIDATED:
                return next_ == IdleClusterBundleStatus.PUBLISHED or next_ == IdleClusterBundleStatus.RETIRED
            case IdleClusterBundleStatus.PUBLISHED:
                match next_:
                    case IdleClusterBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'idle cluster bundle'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.quantity) - float(self.limit), 2)

    def copy(self) -> IdleClusterBundle:
        return IdleClusterBundle(
            code=self.code,
            label=self.label,
            partition=self.partition,
            name=self.name,
            job_id=self.job_id,
            quantity=self.quantity,
            limit=self.limit,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_idle_cluster_bundle(code: str, label: str) -> IdleClusterBundle:
    """Starts a idle cluster bundle in status created."""
    return IdleClusterBundle(
        code=code,
        label=label,
        partition="",
        name="",
        job_id="",
        quantity=0,
        limit=0,
        segment="",
        status=IdleClusterBundleStatus.CREATED,
    )


class IdleClusterBundleRule(Protocol):
    """A rule a idle cluster bundle must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterBundle) -> list[str]: ...


@dataclass
class IdleClusterBundleAllowedNameRule:
    allowed: list[str]

    def check(self, item: IdleClusterBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class IdleClusterBundleCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterBundleRequiredNameRule:
    message: str

    def check(self, item: IdleClusterBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterBundleRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterBundleCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterBundleValidator:
    """Runs every rule of a idle cluster bundle."""

    rules: list[IdleClusterBundleRule]

    def validate(self, item: IdleClusterBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_bundle_validator() -> IdleClusterBundleValidator:
    return IdleClusterBundleValidator(
        rules=[IdleClusterBundleAllowedNameRule(allowed=["capped"]), IdleClusterBundleCodeLengthRule(max_length=3600), IdleClusterBundleRequiredNameRule(message="idle cluster bundle needs a value"), IdleClusterBundleRequiredCodeRule(message="idle cluster bundle needs a value"), IdleClusterBundleCodePrefixRule(prefix="OPS")],
    )


class IdleClusterBundleStore(Protocol):
    """Keeps idle cluster bundles by code."""

    def find(self, code: str) -> IdleClusterBundle | None: ...

    def save(self, item: IdleClusterBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterBundle]: ...


@dataclass
class MemoryIdleClusterBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterBundle]
    order: list[str]

    def find(self, code: str) -> IdleClusterBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterBundle) -> None:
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

    def list(self) -> list[IdleClusterBundle]:
        out: list[IdleClusterBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_bundle_store() -> IdleClusterBundleStore:
    return MemoryIdleClusterBundleStore(items={}, order=[])


@dataclass
class CachedIdleClusterBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterBundleStore
    entries: dict[str, IdleClusterBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterBundle]:
        return self.inner.list()


def new_cached_idle_cluster_bundle_store(
    inner: MemoryIdleClusterBundleStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterBundleStore:
    return CachedIdleClusterBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterBundleQuery:
    """Selects idle cluster bundles. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterBundle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterBundle]) -> list[IdleClusterBundle]:
        matched: list[IdleClusterBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_bundles(
    store: IdleClusterBundleStore,
    query: IdleClusterBundleQuery,
) -> list[IdleClusterBundle]:
    return query.apply(store.list())


@dataclass
class IdleClusterBundleView:
    """How screens and exports show a idle cluster bundle."""

    code: str
    label_text: str
    partition_text: str
    name: str
    job_id: str
    quantity: str
    limit_text: str
    segment_text: str
    status_label: str


def to_idle_cluster_bundle_view(item: IdleClusterBundle) -> IdleClusterBundleView:
    return IdleClusterBundleView(
        code=truncate(item.code, 120),
        label_text=item.label,
        partition_text=truncate(item.partition, 64),
        name=item.name,
        job_id=item.job_id,
        quantity=str(item.quantity),
        limit_text=str(item.limit),
        segment_text=truncate(item.segment, 64),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_bundle_views(items: list[IdleClusterBundle]) -> list[IdleClusterBundleView]:
    views: list[IdleClusterBundleView] = []
    for item in items:
        views.append(to_idle_cluster_bundle_view(item))
    return views


def sum_idle_cluster_bundle_view(view: IdleClusterBundleView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_limit = int(view.limit_text)
    return float(parsed_quantity) + float(parsed_limit)


@dataclass
class IdleClusterBundleService:
    """Moves idle cluster bundles through their life cycle and keeps a journal of what it did."""

    store: IdleClusterBundleStore
    validator: IdleClusterBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_idle_cluster_bundle_service(store: IdleClusterBundleStore, clock: Clock) -> IdleClusterBundleService:
    return IdleClusterBundleService(
        store=store,
        validator=default_idle_cluster_bundle_validator(),
        clock=clock,
        journal=[],
    )


def normalize_idle_cluster_bundle_code(code: str) -> str:
    """Puts a idle cluster bundle code in its canonical ICB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICB-"):
        return clean
    return f"ICB-{clean.replace(' ', '-')}"


def idle_cluster_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def idle_cluster_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_budget_notices_for_bundle(items: list[BudgetNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_idle_cluster_bundles_from_notice(items: list[BudgetNotice]) -> list[IdleClusterBundle]:
    out: list[IdleClusterBundle] = []
    for item in items:
        derived = new_idle_cluster_bundle(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_idle_cluster_bundle(item: IdleClusterBundle) -> float:
    return budget_claim_weight(1, True)
