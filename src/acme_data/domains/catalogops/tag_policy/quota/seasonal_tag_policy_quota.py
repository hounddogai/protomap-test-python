"""Seasonal tag policy quotas: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalTagPolicyQuotaStatus(StrEnum):
    """Where a seasonal tag policy quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalTagPolicyQuota:
    """The record of a seasonal tag policy quota and its current status."""

    code: str
    name: str
    batch_size: int
    visible: bool
    channel: str
    expires_at: int
    region: str
    score: float
    unit: str
    archived: bool
    status: SeasonalTagPolicyQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTagPolicyQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalTagPolicyQuotaStatus) -> bool:
        match self.status:
            case SeasonalTagPolicyQuotaStatus.PROPOSED:
                match next_:
                    case SeasonalTagPolicyQuotaStatus.APPROVED | SeasonalTagPolicyQuotaStatus.REJECTED:
                        return True
                return False
            case SeasonalTagPolicyQuotaStatus.APPROVED:
                match next_:
                    case SeasonalTagPolicyQuotaStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalTagPolicyQuotaStatus.REJECTED:
                match next_:
                    case SeasonalTagPolicyQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalTagPolicyQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal tag policy quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal tag policy quota'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) - float(self.batch_size), 2)

    def copy(self) -> SeasonalTagPolicyQuota:
        return SeasonalTagPolicyQuota(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            visible=self.visible,
            channel=self.channel,
            expires_at=self.expires_at,
            region=self.region,
            score=self.score,
            unit=self.unit,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_tag_policy_quota(code: str, name: str) -> SeasonalTagPolicyQuota:
    """Starts a seasonal tag policy quota in status proposed."""
    return SeasonalTagPolicyQuota(
        code=code,
        name=name,
        batch_size=0,
        visible=False,
        channel="",
        expires_at=0,
        region="",
        score=0.0,
        unit="",
        archived=False,
        status=SeasonalTagPolicyQuotaStatus.PROPOSED,
    )


class SeasonalTagPolicyQuotaRule(Protocol):
    """A rule a seasonal tag policy quota must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTagPolicyQuota) -> list[str]: ...


@dataclass
class SeasonalTagPolicyQuotaNameLengthRule:
    max_length: int

    def check(self, item: SeasonalTagPolicyQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTagPolicyQuotaBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalTagPolicyQuota) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class SeasonalTagPolicyQuotaRequiredChannelRule:
    message: str

    def check(self, item: SeasonalTagPolicyQuota) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTagPolicyQuotaValidator:
    """Runs every rule of a seasonal tag policy quota."""

    rules: list[SeasonalTagPolicyQuotaRule]

    def validate(self, item: SeasonalTagPolicyQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalTagPolicyQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTagPolicyQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_tag_policy_quota_validator() -> SeasonalTagPolicyQuotaValidator:
    return SeasonalTagPolicyQuotaValidator(
        rules=[SeasonalTagPolicyQuotaNameLengthRule(max_length=86400), SeasonalTagPolicyQuotaBatchSizeRangeRule(min=64, max=120), SeasonalTagPolicyQuotaRequiredChannelRule(message="seasonal tag policy quota needs a value")],
    )


class SeasonalTagPolicyQuotaStore(Protocol):
    """Keeps seasonal tag policy quotas by code."""

    def find(self, code: str) -> SeasonalTagPolicyQuota | None: ...

    def save(self, item: SeasonalTagPolicyQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalTagPolicyQuota]: ...


@dataclass
class MemorySeasonalTagPolicyQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalTagPolicyQuota]
    order: list[str]

    def find(self, code: str) -> SeasonalTagPolicyQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalTagPolicyQuota) -> None:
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

    def list(self) -> list[SeasonalTagPolicyQuota]:
        out: list[SeasonalTagPolicyQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_tag_policy_quota_store() -> SeasonalTagPolicyQuotaStore:
    return MemorySeasonalTagPolicyQuotaStore(items={}, order=[])


@dataclass
class CachedSeasonalTagPolicyQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalTagPolicyQuotaStore
    entries: dict[str, SeasonalTagPolicyQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalTagPolicyQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalTagPolicyQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalTagPolicyQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalTagPolicyQuota]:
        return self.inner.list()


def new_cached_seasonal_tag_policy_quota_store(
    inner: MemorySeasonalTagPolicyQuotaStore,
    ttl: int,
    clock: Clock,
) -> SeasonalTagPolicyQuotaStore:
    return CachedSeasonalTagPolicyQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalTagPolicyQuotaQuery:
    """Selects seasonal tag policy quotas. Empty fields match all."""

    channel: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalTagPolicyQuota) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalTagPolicyQuota]) -> list[SeasonalTagPolicyQuota]:
        matched: list[SeasonalTagPolicyQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_tag_policy_quotas(
    store: SeasonalTagPolicyQuotaStore,
    query: SeasonalTagPolicyQuotaQuery,
) -> list[SeasonalTagPolicyQuota]:
    return query.apply(store.list())


@dataclass
class SeasonalTagPolicyQuotaReport:
    """Totals of seasonal tag policy quotas by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_seasonal_tag_policy_quota_report(
    title: str,
    items: list[SeasonalTagPolicyQuota],
    clock: Clock,
) -> SeasonalTagPolicyQuotaReport:
    groups: dict[str, list[SeasonalTagPolicyQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalTagPolicyQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return SeasonalTagPolicyQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalTagPolicyQuotaService:
    """Moves seasonal tag policy quotas through their life cycle and keeps a journal of what it did."""

    store: SeasonalTagPolicyQuotaStore
    validator: SeasonalTagPolicyQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal tag policy quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalTagPolicyQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal tag policy quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalTagPolicyQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_tag_policy_quota_service(
    store: SeasonalTagPolicyQuotaStore,
    clock: Clock,
) -> SeasonalTagPolicyQuotaService:
    return SeasonalTagPolicyQuotaService(
        store=store,
        validator=default_seasonal_tag_policy_quota_validator(),
        clock=clock,
        journal=[],
    )


def merge_seasonal_tag_policy_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_seasonal_tag_policy_quota_code(code: str) -> str:
    """Puts a seasonal tag policy quota code in its canonical STPQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STPQ-"):
        return clean
    return f"STPQ-{clean.replace(' ', '-')}"


def seasonal_tag_policy_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_tag_policy_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
