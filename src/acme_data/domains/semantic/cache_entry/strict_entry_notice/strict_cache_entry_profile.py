"""Strict cache entry profiles: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_claim.adaptive_query_plan_audit import (
    normalize_adaptive_query_plan_audit_code,
)
from acme_data.domains.semantic.query_plan.plan_claim.global_query_plan_claim import GlobalQueryPlanClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictCacheEntryProfileStatus(StrEnum):
    """Where a strict cache entry profile is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictCacheEntryProfile:
    """One strict cache entry profile, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    row_count: int
    amount: float
    region: str
    owner_team: str
    model_id: str
    created_at: int
    margin: float
    feature_name: str
    status: StrictCacheEntryProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCacheEntryProfileStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictCacheEntryProfileStatus) -> bool:
        match self.status:
            case StrictCacheEntryProfileStatus.DRAFT:
                return next_ == StrictCacheEntryProfileStatus.CLOSED
            case StrictCacheEntryProfileStatus.PENDING:
                match next_:
                    case StrictCacheEntryProfileStatus.SUSPENDED:
                        return True
                return False
            case StrictCacheEntryProfileStatus.ACTIVE:
                match next_:
                    case StrictCacheEntryProfileStatus.CLOSED:
                        return True
                return False
            case StrictCacheEntryProfileStatus.SUSPENDED:
                match next_:
                    case StrictCacheEntryProfileStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCacheEntryProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cache entry profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'strict cache entry profile'} {self.code}"

    def net_value(self) -> float:
        return round(self.amount - self.margin, 2)

    def copy(self) -> StrictCacheEntryProfile:
        return StrictCacheEntryProfile(
            code=self.code,
            name=self.name,
            partition=self.partition,
            row_count=self.row_count,
            amount=self.amount,
            region=self.region,
            owner_team=self.owner_team,
            model_id=self.model_id,
            created_at=self.created_at,
            margin=self.margin,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_cache_entry_profile(code: str, name: str) -> StrictCacheEntryProfile:
    """Starts a strict cache entry profile in status draft."""
    return StrictCacheEntryProfile(
        code=code,
        name=name,
        partition="",
        row_count=0,
        amount=0.0,
        region="",
        owner_team="",
        model_id="",
        created_at=0,
        margin=0.0,
        feature_name="",
        status=StrictCacheEntryProfileStatus.DRAFT,
    )


class StrictCacheEntryProfileRule(Protocol):
    """A rule a strict cache entry profile must pass. Check returns its problems, or none."""

    def check(self, item: StrictCacheEntryProfile) -> list[str]: ...


@dataclass
class StrictCacheEntryProfileRequiredCodeRule:
    message: str

    def check(self, item: StrictCacheEntryProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCacheEntryProfileAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictCacheEntryProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class StrictCacheEntryProfileRequiredRegionRule:
    message: str

    def check(self, item: StrictCacheEntryProfile) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCacheEntryProfileMarginRangeRule:
    min: float
    max: float

    def check(self, item: StrictCacheEntryProfile) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StrictCacheEntryProfileValidator:
    """Runs every rule of a strict cache entry profile."""

    rules: list[StrictCacheEntryProfileRule]

    def validate(self, item: StrictCacheEntryProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCacheEntryProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCacheEntryProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cache_entry_profile_validator() -> StrictCacheEntryProfileValidator:
    return StrictCacheEntryProfileValidator(
        rules=[StrictCacheEntryProfileRequiredCodeRule(message="strict cache entry profile needs this field"), StrictCacheEntryProfileAllowedCodeRule(allowed=["capped"]), StrictCacheEntryProfileRequiredRegionRule(message="strict cache entry profile needs this field"), StrictCacheEntryProfileMarginRangeRule(min=1.7, max=3568.1)],
    )


class StrictCacheEntryProfileStore(Protocol):
    """Keeps strict cache entry profiles by code."""

    def find(self, code: str) -> StrictCacheEntryProfile | None: ...

    def save(self, item: StrictCacheEntryProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCacheEntryProfile]: ...


@dataclass
class MemoryStrictCacheEntryProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCacheEntryProfile]
    order: list[str]

    def find(self, code: str) -> StrictCacheEntryProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCacheEntryProfile) -> None:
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

    def list(self) -> list[StrictCacheEntryProfile]:
        out: list[StrictCacheEntryProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cache_entry_profile_store() -> StrictCacheEntryProfileStore:
    return MemoryStrictCacheEntryProfileStore(items={}, order=[])


@dataclass
class CachedStrictCacheEntryProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCacheEntryProfileStore
    entries: dict[str, StrictCacheEntryProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCacheEntryProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCacheEntryProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCacheEntryProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCacheEntryProfile]:
        return self.inner.list()


def new_cached_strict_cache_entry_profile_store(
    inner: MemoryStrictCacheEntryProfileStore,
    ttl: int,
    clock: Clock,
) -> StrictCacheEntryProfileStore:
    return CachedStrictCacheEntryProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCacheEntryProfileQuery:
    """Selects strict cache entry profiles. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCacheEntryProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCacheEntryProfile]) -> list[StrictCacheEntryProfile]:
        matched: list[StrictCacheEntryProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cache_entry_profiles(
    store: StrictCacheEntryProfileStore,
    query: StrictCacheEntryProfileQuery,
) -> list[StrictCacheEntryProfile]:
    return query.apply(store.list())


@dataclass
class StrictCacheEntryProfileReport:
    """Totals of strict cache entry profiles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_strict_cache_entry_profile_report(
    title: str,
    items: list[StrictCacheEntryProfile],
    clock: Clock,
) -> StrictCacheEntryProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictCacheEntryProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictCacheEntryProfileService:
    """Moves strict cache entry profiles through their life cycle and keeps a journal of what it did."""

    store: StrictCacheEntryProfileStore
    validator: StrictCacheEntryProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictCacheEntryProfileStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictCacheEntryProfileStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_cache_entry_profile_service(
    store: StrictCacheEntryProfileStore,
    clock: Clock,
) -> StrictCacheEntryProfileService:
    return StrictCacheEntryProfileService(
        store=store,
        validator=default_strict_cache_entry_profile_validator(),
        clock=clock,
        journal=[],
    )


def classify_strict_cache_entry_profile(score: float) -> str:
    """Names the band a strict cache entry profile score falls in."""
    if score < 9.1:
        return "minimal"
    if score < 73.2:
        return "high"
    if score < 77.4:
        return "elevated"
    return "medium"


def strict_cache_entry_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_strict_cache_entry_profile_code(code: str) -> str:
    """Puts a strict cache entry profile code in its canonical SCEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCEP-"):
        return clean
    return f"SCEP-{clean.replace(' ', '-')}"


def probe_strict_cache_entry_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-cache-entry-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_query_plan_claims_for_profile(items: list[GlobalQueryPlanClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_strict_cache_entry_profiles_from_claim(
    items: list[GlobalQueryPlanClaim],
) -> list[StrictCacheEntryProfile]:
    out: list[StrictCacheEntryProfile] = []
    for item in items:
        derived = new_strict_cache_entry_profile(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_strict_cache_entry_profile(item: StrictCacheEntryProfile) -> str:
    return normalize_adaptive_query_plan_audit_code(item.code)
