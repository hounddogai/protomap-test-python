"""Deployment policies: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class DeploymentPolicyStatus(StrEnum):
    """Where a deployment policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentPolicy:
    """A deployment policy. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    archived: bool
    column: str
    quantity: int
    status: DeploymentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentPolicyStatus) -> bool:
        match self.status:
            case DeploymentPolicyStatus.PLANNED:
                match next_:
                    case DeploymentPolicyStatus.CANCELLED:
                        return True
                return False
            case DeploymentPolicyStatus.SCHEDULED:
                return next_ == DeploymentPolicyStatus.COMPLETED or next_ == DeploymentPolicyStatus.CANCELLED
            case DeploymentPolicyStatus.IN_PROGRESS:
                return next_ == DeploymentPolicyStatus.CANCELLED
            case DeploymentPolicyStatus.COMPLETED:
                return next_ == DeploymentPolicyStatus.CANCELLED
        return False

    def move_to(self, next_: DeploymentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'deployment policy'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> DeploymentPolicy:
        return DeploymentPolicy(
            code=self.code,
            title=self.title,
            currency=self.currency,
            archived=self.archived,
            column=self.column,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_deployment_policy(code: str, title: str) -> DeploymentPolicy:
    """Starts a deployment policy in status planned."""
    return DeploymentPolicy(
        code=code,
        title=title,
        currency="",
        archived=False,
        column="",
        quantity=0,
        status=DeploymentPolicyStatus.PLANNED,
    )


class DeploymentPolicyRule(Protocol):
    """A rule a deployment policy must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentPolicy) -> list[str]: ...


@dataclass
class DeploymentPolicyArchivedGuardRule:
    limit: int

    def check(self, item: DeploymentPolicy) -> list[str]:
        if item.archived and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while archived"]
        return []


@dataclass
class DeploymentPolicyRequiredCurrencyRule:
    message: str

    def check(self, item: DeploymentPolicy) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentPolicyCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentPolicyRequiredTitleRule:
    message: str

    def check(self, item: DeploymentPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentPolicyTitleLengthRule:
    max_length: int

    def check(self, item: DeploymentPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeploymentPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class DeploymentPolicyValidator:
    """Runs every rule of a deployment policy."""

    rules: list[DeploymentPolicyRule]

    def validate(self, item: DeploymentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_policy_validator() -> DeploymentPolicyValidator:
    return DeploymentPolicyValidator(
        rules=[DeploymentPolicyArchivedGuardRule(limit=16), DeploymentPolicyRequiredCurrencyRule(message="deployment policy needs an entry"), DeploymentPolicyCodePrefixRule(prefix="REF"), DeploymentPolicyRequiredTitleRule(message="deployment policy needs this field"), DeploymentPolicyTitleLengthRule(max_length=86400), DeploymentPolicyAllowedCodeRule(allowed=["capped", "primary"])],
    )


class DeploymentPolicyStore(Protocol):
    """Keeps deployment policies by code."""

    def find(self, code: str) -> DeploymentPolicy | None: ...

    def save(self, item: DeploymentPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentPolicy]: ...


@dataclass
class MemoryDeploymentPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentPolicy]
    order: list[str]

    def find(self, code: str) -> DeploymentPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentPolicy) -> None:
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

    def list(self) -> list[DeploymentPolicy]:
        out: list[DeploymentPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_policy_store() -> DeploymentPolicyStore:
    return MemoryDeploymentPolicyStore(items={}, order=[])


@dataclass
class CachedDeploymentPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentPolicyStore
    entries: dict[str, DeploymentPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentPolicy]:
        return self.inner.list()


def new_cached_deployment_policy_store(
    inner: MemoryDeploymentPolicyStore,
    ttl: int,
    clock: Clock,
) -> DeploymentPolicyStore:
    return CachedDeploymentPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentPolicyQuery:
    """Selects deployment policies. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentPolicy]) -> list[DeploymentPolicy]:
        matched: list[DeploymentPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_policies(store: DeploymentPolicyStore, query: DeploymentPolicyQuery) -> list[DeploymentPolicy]:
    return query.apply(store.list())


@dataclass
class DeploymentPolicyView:
    """How screens and exports show a deployment policy."""

    code: str
    title: str
    currency: str
    archived: str
    column: str
    quantity: str
    status_label: str


def to_deployment_policy_view(item: DeploymentPolicy) -> DeploymentPolicyView:
    return DeploymentPolicyView(
        code=item.code,
        title=item.title,
        currency=truncate(item.currency, 40),
        archived=f"{item.archived}",
        column=item.column,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_policy_views(items: list[DeploymentPolicy]) -> list[DeploymentPolicyView]:
    views: list[DeploymentPolicyView] = []
    for item in items:
        views.append(to_deployment_policy_view(item))
    return views


def sum_deployment_policy_view(view: DeploymentPolicyView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def classify_deployment_policy(score: float) -> str:
    """Names the band a deployment policy score falls in."""
    if score < 92.2:
        return "low"
    if score < 95.6:
        return "minimal"
    return "elevated"


def normalize_deployment_policy_code(code: str) -> str:
    """Puts a deployment policy code in its canonical DP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DP-"):
        return clean
    return f"DP-{clean.replace(' ', '-')}"
