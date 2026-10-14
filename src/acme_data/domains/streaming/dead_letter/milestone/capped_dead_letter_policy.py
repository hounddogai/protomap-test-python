"""Capped dead letter policies: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedDeadLetterPolicyStatus(StrEnum):
    """Where a capped dead letter policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedDeadLetterPolicy:
    """The record of a capped dead letter policy and its current status."""

    code: str
    title: str
    owner_id: str
    floor_value: float
    null_ratio: float
    weight: float
    status: CappedDeadLetterPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeadLetterPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedDeadLetterPolicyStatus) -> bool:
        match self.status:
            case CappedDeadLetterPolicyStatus.PROPOSED:
                match next_:
                    case CappedDeadLetterPolicyStatus.APPROVED | CappedDeadLetterPolicyStatus.WITHDRAWN:
                        return True
                return False
            case CappedDeadLetterPolicyStatus.APPROVED:
                match next_:
                    case CappedDeadLetterPolicyStatus.REJECTED:
                        return True
                return False
            case CappedDeadLetterPolicyStatus.REJECTED:
                match next_:
                    case CappedDeadLetterPolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedDeadLetterPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped dead letter policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped dead letter policy'} {self.code}"

    def projected_total(self) -> float:
        return round(self.weight * self.null_ratio, 2)

    def copy(self) -> CappedDeadLetterPolicy:
        return CappedDeadLetterPolicy(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            floor_value=self.floor_value,
            null_ratio=self.null_ratio,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_dead_letter_policy(code: str, title: str) -> CappedDeadLetterPolicy:
    """Starts a capped dead letter policy in status proposed."""
    return CappedDeadLetterPolicy(
        code=code,
        title=title,
        owner_id="",
        floor_value=0.0,
        null_ratio=0.0,
        weight=0.0,
        status=CappedDeadLetterPolicyStatus.PROPOSED,
    )


class CappedDeadLetterPolicyRule(Protocol):
    """A rule a capped dead letter policy must pass. Check returns its problems, or none."""

    def check(self, item: CappedDeadLetterPolicy) -> list[str]: ...


@dataclass
class CappedDeadLetterPolicyRequiredOwnerIdRule:
    message: str

    def check(self, item: CappedDeadLetterPolicy) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeadLetterPolicyWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedDeadLetterPolicy) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class CappedDeadLetterPolicyAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CappedDeadLetterPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class CappedDeadLetterPolicyRequiredCodeRule:
    message: str

    def check(self, item: CappedDeadLetterPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeadLetterPolicyValidator:
    """Runs every rule of a capped dead letter policy."""

    rules: list[CappedDeadLetterPolicyRule]

    def validate(self, item: CappedDeadLetterPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedDeadLetterPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDeadLetterPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_dead_letter_policy_validator() -> CappedDeadLetterPolicyValidator:
    return CappedDeadLetterPolicyValidator(
        rules=[CappedDeadLetterPolicyRequiredOwnerIdRule(message="capped dead letter policy needs a value"), CappedDeadLetterPolicyWeightRangeRule(min=2.9, max=1499.5), CappedDeadLetterPolicyAllowedTitleRule(allowed=["regional", "fallback"]), CappedDeadLetterPolicyRequiredCodeRule(message="capped dead letter policy needs an entry")],
    )


class CappedDeadLetterPolicyStore(Protocol):
    """Keeps capped dead letter policies by code."""

    def find(self, code: str) -> CappedDeadLetterPolicy | None: ...

    def save(self, item: CappedDeadLetterPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDeadLetterPolicy]: ...


@dataclass
class MemoryCappedDeadLetterPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDeadLetterPolicy]
    order: list[str]

    def find(self, code: str) -> CappedDeadLetterPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDeadLetterPolicy) -> None:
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

    def list(self) -> list[CappedDeadLetterPolicy]:
        out: list[CappedDeadLetterPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_dead_letter_policy_store() -> CappedDeadLetterPolicyStore:
    return MemoryCappedDeadLetterPolicyStore(items={}, order=[])


@dataclass
class CachedCappedDeadLetterPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDeadLetterPolicyStore
    entries: dict[str, CappedDeadLetterPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDeadLetterPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDeadLetterPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDeadLetterPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDeadLetterPolicy]:
        return self.inner.list()


def new_cached_capped_dead_letter_policy_store(
    inner: MemoryCappedDeadLetterPolicyStore,
    ttl: int,
    clock: Clock,
) -> CappedDeadLetterPolicyStore:
    return CachedCappedDeadLetterPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDeadLetterPolicyQuery:
    """Selects capped dead letter policies. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDeadLetterPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDeadLetterPolicy]) -> list[CappedDeadLetterPolicy]:
        matched: list[CappedDeadLetterPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_dead_letter_policies(
    store: CappedDeadLetterPolicyStore,
    query: CappedDeadLetterPolicyQuery,
) -> list[CappedDeadLetterPolicy]:
    return query.apply(store.list())


@dataclass
class CappedDeadLetterPolicyView:
    """How screens and exports show a capped dead letter policy."""

    code: str
    title: str
    owner_id_text: str
    floor_value: str
    null_ratio_text: str
    weight: str
    status_label: str


def to_capped_dead_letter_policy_view(item: CappedDeadLetterPolicy) -> CappedDeadLetterPolicyView:
    return CappedDeadLetterPolicyView(
        code=item.code,
        title=item.title,
        owner_id_text=item.owner_id,
        floor_value=format(item.floor_value, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_dead_letter_policy_views(items: list[CappedDeadLetterPolicy]) -> list[CappedDeadLetterPolicyView]:
    views: list[CappedDeadLetterPolicyView] = []
    for item in items:
        views.append(to_capped_dead_letter_policy_view(item))
    return views


def sum_capped_dead_letter_policy_view(view: CappedDeadLetterPolicyView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_weight = float(view.weight)
    return parsed_floor_value + parsed_null_ratio + parsed_weight


def capped_dead_letter_policy_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_dead_letter_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def capped_dead_letter_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47397.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47397.0:
            break
        spent += amount
        accepted += 1
    return accepted
