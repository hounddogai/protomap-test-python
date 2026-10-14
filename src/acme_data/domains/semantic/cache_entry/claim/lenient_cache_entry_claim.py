"""Lenient cache entry claims: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientCacheEntryClaimStatus(StrEnum):
    """Where a lenient cache entry claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientCacheEntryClaim:
    """A lenient cache entry claim. Its code is unique within a tenant."""

    code: str
    label: str
    retries: int
    sequence: int
    window_days: int
    schema_version: int
    version: int
    category: str
    region: str
    archived: bool
    rate: float
    status: LenientCacheEntryClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCacheEntryClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCacheEntryClaimStatus) -> bool:
        match self.status:
            case LenientCacheEntryClaimStatus.REQUESTED:
                return next_ == LenientCacheEntryClaimStatus.EXPIRED
            case LenientCacheEntryClaimStatus.GRANTED:
                match next_:
                    case LenientCacheEntryClaimStatus.EXPIRED:
                        return True
                return False
            case LenientCacheEntryClaimStatus.REVOKED:
                return next_ == LenientCacheEntryClaimStatus.EXPIRED
        return False

    def move_to(self, next_: LenientCacheEntryClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cache entry claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) + self.rate, 2)

    def copy(self) -> LenientCacheEntryClaim:
        return LenientCacheEntryClaim(
            code=self.code,
            label=self.label,
            retries=self.retries,
            sequence=self.sequence,
            window_days=self.window_days,
            schema_version=self.schema_version,
            version=self.version,
            category=self.category,
            region=self.region,
            archived=self.archived,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_cache_entry_claim(code: str, label: str) -> LenientCacheEntryClaim:
    """Starts a lenient cache entry claim in status requested."""
    return LenientCacheEntryClaim(
        code=code,
        label=label,
        retries=0,
        sequence=0,
        window_days=0,
        schema_version=0,
        version=0,
        category="",
        region="",
        archived=False,
        rate=0.0,
        status=LenientCacheEntryClaimStatus.REQUESTED,
    )


class LenientCacheEntryClaimRule(Protocol):
    """A rule a lenient cache entry claim must pass. Check returns its problems, or none."""

    def check(self, item: LenientCacheEntryClaim) -> list[str]: ...


@dataclass
class LenientCacheEntryClaimRequiredRegionRule:
    message: str

    def check(self, item: LenientCacheEntryClaim) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCacheEntryClaimSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientCacheEntryClaim) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class LenientCacheEntryClaimRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LenientCacheEntryClaim) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCacheEntryClaimRequiredCategoryRule:
    message: str

    def check(self, item: LenientCacheEntryClaim) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCacheEntryClaimValidator:
    """Runs every rule of a lenient cache entry claim."""

    rules: list[LenientCacheEntryClaimRule]

    def validate(self, item: LenientCacheEntryClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCacheEntryClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCacheEntryClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cache_entry_claim_validator() -> LenientCacheEntryClaimValidator:
    return LenientCacheEntryClaimValidator(
        rules=[LenientCacheEntryClaimRequiredRegionRule(message="lenient cache entry claim needs this field"), LenientCacheEntryClaimSchemaVersionRangeRule(min=16, max=32), LenientCacheEntryClaimRetriesRangeRule(min=255, max=3600), LenientCacheEntryClaimRequiredCategoryRule(message="lenient cache entry claim needs an entry")],
    )


class LenientCacheEntryClaimStore(Protocol):
    """Keeps lenient cache entry claims by code."""

    def find(self, code: str) -> LenientCacheEntryClaim | None: ...

    def save(self, item: LenientCacheEntryClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCacheEntryClaim]: ...


@dataclass
class MemoryLenientCacheEntryClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCacheEntryClaim]
    order: list[str]

    def find(self, code: str) -> LenientCacheEntryClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCacheEntryClaim) -> None:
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

    def list(self) -> list[LenientCacheEntryClaim]:
        out: list[LenientCacheEntryClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cache_entry_claim_store() -> LenientCacheEntryClaimStore:
    return MemoryLenientCacheEntryClaimStore(items={}, order=[])


@dataclass
class CachedLenientCacheEntryClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCacheEntryClaimStore
    entries: dict[str, LenientCacheEntryClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCacheEntryClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCacheEntryClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCacheEntryClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCacheEntryClaim]:
        return self.inner.list()


def new_cached_lenient_cache_entry_claim_store(
    inner: MemoryLenientCacheEntryClaimStore,
    ttl: int,
    clock: Clock,
) -> LenientCacheEntryClaimStore:
    return CachedLenientCacheEntryClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCacheEntryClaimQuery:
    """Selects lenient cache entry claims. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCacheEntryClaim) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCacheEntryClaim]) -> list[LenientCacheEntryClaim]:
        matched: list[LenientCacheEntryClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cache_entry_claims(
    store: LenientCacheEntryClaimStore,
    query: LenientCacheEntryClaimQuery,
) -> list[LenientCacheEntryClaim]:
    return query.apply(store.list())


@dataclass
class LenientCacheEntryClaimView:
    """How screens and exports show a lenient cache entry claim."""

    code: str
    label: str
    retries: str
    sequence: str
    window_days: str
    schema_version: str
    version: str
    category: str
    region: str
    archived: str
    rate_text: str
    status_label: str


def to_lenient_cache_entry_claim_view(item: LenientCacheEntryClaim) -> LenientCacheEntryClaimView:
    return LenientCacheEntryClaimView(
        code=item.code,
        label=truncate(item.label, 40),
        retries=str(item.retries),
        sequence=str(item.sequence),
        window_days=str(item.window_days),
        schema_version=str(item.schema_version),
        version=str(item.version),
        category=item.category,
        region=item.region,
        archived=f"{item.archived}",
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_cache_entry_claim_views(items: list[LenientCacheEntryClaim]) -> list[LenientCacheEntryClaimView]:
    views: list[LenientCacheEntryClaimView] = []
    for item in items:
        views.append(to_lenient_cache_entry_claim_view(item))
    return views


def sum_lenient_cache_entry_claim_view(view: LenientCacheEntryClaimView) -> float:
    parsed_retries = int(view.retries)
    parsed_sequence = int(view.sequence)
    parsed_window_days = int(view.window_days)
    return float(parsed_retries) + float(parsed_sequence) + float(parsed_window_days)


def normalize_lenient_cache_entry_claim_code(code: str) -> str:
    """Puts a lenient cache entry claim code in its canonical LCEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCEC-"):
        return clean
    return f"LCEC-{clean.replace(' ', '-')}"


def classify_lenient_cache_entry_claim(score: float) -> str:
    """Names the band a lenient cache entry claim score falls in."""
    if score < 58.3:
        return "minimal"
    if score < 63.2:
        return "high"
    if score < 74.5:
        return "watch"
    if score < 75.6:
        return "elevated"
    return "medium"


def lenient_cache_entry_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4464.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4464.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_cache_entry_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-cache-entry-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
