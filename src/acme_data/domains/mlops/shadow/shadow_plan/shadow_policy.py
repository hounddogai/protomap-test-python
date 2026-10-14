"""Shadow policies: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ShadowPolicyStatus(StrEnum):
    """Where a shadow policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ShadowPolicy:
    """One shadow policy, with what the planners need to act on it."""

    code: str
    label: str
    limit: int
    created_at: int
    column: str
    checksum: str
    accuracy: float
    capacity: int
    contact_email: str
    currency: str
    expires_at: int
    status: ShadowPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowPolicyStatus) -> bool:
        match self.status:
            case ShadowPolicyStatus.REQUESTED:
                return next_ == ShadowPolicyStatus.GRANTED or next_ == ShadowPolicyStatus.EXPIRED
            case ShadowPolicyStatus.GRANTED:
                return next_ == ShadowPolicyStatus.REVOKED or next_ == ShadowPolicyStatus.EXPIRED
            case ShadowPolicyStatus.REVOKED:
                return next_ == ShadowPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: ShadowPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'shadow policy'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.expires_at) - float(self.limit), 2)

    def copy(self) -> ShadowPolicy:
        return ShadowPolicy(
            code=self.code,
            label=self.label,
            limit=self.limit,
            created_at=self.created_at,
            column=self.column,
            checksum=self.checksum,
            accuracy=self.accuracy,
            capacity=self.capacity,
            contact_email=self.contact_email,
            currency=self.currency,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_policy(code: str, label: str) -> ShadowPolicy:
    """Starts a shadow policy in status requested."""
    return ShadowPolicy(
        code=code,
        label=label,
        limit=0,
        created_at=0,
        column="",
        checksum="",
        accuracy=0.0,
        capacity=0,
        contact_email="",
        currency="",
        expires_at=0,
        status=ShadowPolicyStatus.REQUESTED,
    )


class ShadowPolicyRule(Protocol):
    """A rule a shadow policy must pass. Check returns its problems, or none."""

    def check(self, item: ShadowPolicy) -> list[str]: ...


@dataclass
class ShadowPolicyRequiredChecksumRule:
    message: str

    def check(self, item: ShadowPolicy) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowPolicyRequiredCodeRule:
    message: str

    def check(self, item: ShadowPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowPolicyCodePrefixRule:
    prefix: str

    def check(self, item: ShadowPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowPolicyAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: ShadowPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class ShadowPolicyValidator:
    """Runs every rule of a shadow policy."""

    rules: list[ShadowPolicyRule]

    def validate(self, item: ShadowPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_policy_validator() -> ShadowPolicyValidator:
    return ShadowPolicyValidator(
        rules=[ShadowPolicyRequiredChecksumRule(message="shadow policy needs a value"), ShadowPolicyRequiredCodeRule(message="shadow policy needs an entry"), ShadowPolicyCodePrefixRule(prefix="Q"), ShadowPolicyAllowedContactEmailRule(allowed=["rolling", "rolling", "batched"])],
    )


class ShadowPolicyStore(Protocol):
    """Keeps shadow policies by code."""

    def find(self, code: str) -> ShadowPolicy | None: ...

    def save(self, item: ShadowPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowPolicy]: ...


@dataclass
class MemoryShadowPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowPolicy]
    order: list[str]

    def find(self, code: str) -> ShadowPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowPolicy) -> None:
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

    def list(self) -> list[ShadowPolicy]:
        out: list[ShadowPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_policy_store() -> ShadowPolicyStore:
    return MemoryShadowPolicyStore(items={}, order=[])


@dataclass
class CachedShadowPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowPolicyStore
    entries: dict[str, ShadowPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowPolicy]:
        return self.inner.list()


def new_cached_shadow_policy_store(inner: MemoryShadowPolicyStore, ttl: int, clock: Clock) -> ShadowPolicyStore:
    return CachedShadowPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowPolicyQuery:
    """Selects shadow policies. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowPolicy]) -> list[ShadowPolicy]:
        matched: list[ShadowPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_policies(store: ShadowPolicyStore, query: ShadowPolicyQuery) -> list[ShadowPolicy]:
    return query.apply(store.list())


@dataclass
class ShadowPolicyView:
    """How screens and exports show a shadow policy."""

    code: str
    label: str
    limit: str
    created_at_text: str
    column_text: str
    checksum: str
    accuracy: str
    capacity: str
    contact_email: str
    currency: str
    expires_at: str
    status_label: str


def to_shadow_policy_view(item: ShadowPolicy) -> ShadowPolicyView:
    return ShadowPolicyView(
        code=item.code,
        label=item.label,
        limit=str(item.limit),
        created_at_text=str(item.created_at),
        column_text=truncate(item.column, 120),
        checksum=item.checksum,
        accuracy=format(item.accuracy, ".2f"),
        capacity=str(item.capacity),
        contact_email=truncate(item.contact_email, 80),
        currency=item.currency,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_policy_views(items: list[ShadowPolicy]) -> list[ShadowPolicyView]:
    views: list[ShadowPolicyView] = []
    for item in items:
        views.append(to_shadow_policy_view(item))
    return views


def sum_shadow_policy_view(view: ShadowPolicyView) -> float:
    parsed_limit = int(view.limit)
    parsed_created_at = int(view.created_at_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_limit) + float(parsed_created_at) + parsed_accuracy


@dataclass
class ShadowPolicyReport:
    """Totals of shadow policies by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_shadow_policy_report(title: str, items: list[ShadowPolicy], clock: Clock) -> ShadowPolicyReport:
    groups: dict[str, list[ShadowPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ShadowPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def shadow_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_shadow_policy(score: float) -> str:
    """Names the band a shadow policy score falls in."""
    if score < 2.1:
        return "elevated"
    if score < 36.7:
        return "minimal"
    if score < 64.5:
        return "high"
    return "low"
