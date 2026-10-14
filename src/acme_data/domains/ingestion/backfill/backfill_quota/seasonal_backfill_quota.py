"""Seasonal backfill quotas: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalBackfillQuotaStatus(StrEnum):
    """Where a seasonal backfill quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalBackfillQuota:
    """A seasonal backfill quota. Its code is unique within a tenant."""

    code: str
    label: str
    threshold: float
    owner_team: str
    weight: float
    status: SeasonalBackfillQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBackfillQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBackfillQuotaStatus) -> bool:
        match self.status:
            case SeasonalBackfillQuotaStatus.DRAFT:
                return next_ == SeasonalBackfillQuotaStatus.CLOSED
            case SeasonalBackfillQuotaStatus.PENDING:
                return next_ == SeasonalBackfillQuotaStatus.SUSPENDED
            case SeasonalBackfillQuotaStatus.ACTIVE:
                return next_ == SeasonalBackfillQuotaStatus.SUSPENDED
            case SeasonalBackfillQuotaStatus.SUSPENDED:
                return next_ == SeasonalBackfillQuotaStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalBackfillQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal backfill quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(self.weight - self.threshold, 2)

    def copy(self) -> SeasonalBackfillQuota:
        return SeasonalBackfillQuota(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            owner_team=self.owner_team,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_backfill_quota(code: str, label: str) -> SeasonalBackfillQuota:
    """Starts a seasonal backfill quota in status draft."""
    return SeasonalBackfillQuota(
        code=code,
        label=label,
        threshold=0.0,
        owner_team="",
        weight=0.0,
        status=SeasonalBackfillQuotaStatus.DRAFT,
    )


class SeasonalBackfillQuotaRule(Protocol):
    """A rule a seasonal backfill quota must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBackfillQuota) -> list[str]: ...


@dataclass
class SeasonalBackfillQuotaOwnerTeamLengthRule:
    max_length: int

    def check(self, item: SeasonalBackfillQuota) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBackfillQuotaLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalBackfillQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBackfillQuotaRequiredOwnerTeamRule:
    message: str

    def check(self, item: SeasonalBackfillQuota) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBackfillQuotaValidator:
    """Runs every rule of a seasonal backfill quota."""

    rules: list[SeasonalBackfillQuotaRule]

    def validate(self, item: SeasonalBackfillQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalBackfillQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBackfillQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_backfill_quota_validator() -> SeasonalBackfillQuotaValidator:
    return SeasonalBackfillQuotaValidator(
        rules=[SeasonalBackfillQuotaOwnerTeamLengthRule(max_length=80), SeasonalBackfillQuotaLabelLengthRule(max_length=32), SeasonalBackfillQuotaRequiredOwnerTeamRule(message="seasonal backfill quota needs a value")],
    )


class SeasonalBackfillQuotaStore(Protocol):
    """Keeps seasonal backfill quotas by code."""

    def find(self, code: str) -> SeasonalBackfillQuota | None: ...

    def save(self, item: SeasonalBackfillQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalBackfillQuota]: ...


@dataclass
class MemorySeasonalBackfillQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalBackfillQuota]
    order: list[str]

    def find(self, code: str) -> SeasonalBackfillQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalBackfillQuota) -> None:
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

    def list(self) -> list[SeasonalBackfillQuota]:
        out: list[SeasonalBackfillQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_backfill_quota_store() -> SeasonalBackfillQuotaStore:
    return MemorySeasonalBackfillQuotaStore(items={}, order=[])


@dataclass
class CachedSeasonalBackfillQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalBackfillQuotaStore
    entries: dict[str, SeasonalBackfillQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalBackfillQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalBackfillQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalBackfillQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalBackfillQuota]:
        return self.inner.list()


def new_cached_seasonal_backfill_quota_store(
    inner: MemorySeasonalBackfillQuotaStore,
    ttl: int,
    clock: Clock,
) -> SeasonalBackfillQuotaStore:
    return CachedSeasonalBackfillQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalBackfillQuotaQuery:
    """Selects seasonal backfill quotas. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalBackfillQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalBackfillQuota]) -> list[SeasonalBackfillQuota]:
        matched: list[SeasonalBackfillQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_backfill_quotas(
    store: SeasonalBackfillQuotaStore,
    query: SeasonalBackfillQuotaQuery,
) -> list[SeasonalBackfillQuota]:
    return query.apply(store.list())


@dataclass
class SeasonalBackfillQuotaView:
    """How screens and exports show a seasonal backfill quota."""

    code_text: str
    label: str
    threshold: str
    owner_team_text: str
    weight_text: str
    status_label: str


def to_seasonal_backfill_quota_view(item: SeasonalBackfillQuota) -> SeasonalBackfillQuotaView:
    return SeasonalBackfillQuotaView(
        code_text=truncate(item.code, 40),
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        owner_team_text=item.owner_team,
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_backfill_quota_views(items: list[SeasonalBackfillQuota]) -> list[SeasonalBackfillQuotaView]:
    views: list[SeasonalBackfillQuotaView] = []
    for item in items:
        views.append(to_seasonal_backfill_quota_view(item))
    return views


def sum_seasonal_backfill_quota_view(view: SeasonalBackfillQuotaView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_weight = float(view.weight_text)
    return parsed_threshold + parsed_weight


@dataclass
class SeasonalBackfillQuotaDesk:
    """Moves seasonal backfill quotas through their life cycle and keeps a journal of what it did."""

    store: SeasonalBackfillQuotaStore
    validator: SeasonalBackfillQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal backfill quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalBackfillQuotaStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal backfill quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalBackfillQuotaStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_seasonal_backfill_quota_desk(store: SeasonalBackfillQuotaStore, clock: Clock) -> SeasonalBackfillQuotaDesk:
    return SeasonalBackfillQuotaDesk(
        store=store,
        validator=default_seasonal_backfill_quota_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_backfill_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def seasonal_backfill_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92797.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92797.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_backfill_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_backfill_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-backfill-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
