"""Global glossary term quotas: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class GlobalGlossaryTermQuotaStatus(StrEnum):
    """Where a global glossary term quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalGlossaryTermQuota:
    """A global glossary term quota as the glossary term team keeps it."""

    code: str
    name: str
    region: str
    score: float
    owner_id: str
    locale: str
    minimum: float
    ceiling: float
    status: GlobalGlossaryTermQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGlossaryTermQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalGlossaryTermQuotaStatus) -> bool:
        match self.status:
            case GlobalGlossaryTermQuotaStatus.REQUESTED:
                return next_ == GlobalGlossaryTermQuotaStatus.GRANTED or next_ == GlobalGlossaryTermQuotaStatus.REVOKED
            case GlobalGlossaryTermQuotaStatus.GRANTED:
                match next_:
                    case GlobalGlossaryTermQuotaStatus.REVOKED:
                        return True
                return False
            case GlobalGlossaryTermQuotaStatus.REVOKED:
                match next_:
                    case GlobalGlossaryTermQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalGlossaryTermQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global glossary term quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global glossary term quota'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.minimum + self.ceiling, 2)

    def copy(self) -> GlobalGlossaryTermQuota:
        return GlobalGlossaryTermQuota(
            code=self.code,
            name=self.name,
            region=self.region,
            score=self.score,
            owner_id=self.owner_id,
            locale=self.locale,
            minimum=self.minimum,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_glossary_term_quota(code: str, name: str) -> GlobalGlossaryTermQuota:
    """Starts a global glossary term quota in status requested."""
    return GlobalGlossaryTermQuota(
        code=code,
        name=name,
        region="",
        score=0.0,
        owner_id="",
        locale="",
        minimum=0.0,
        ceiling=0.0,
        status=GlobalGlossaryTermQuotaStatus.REQUESTED,
    )


class GlobalGlossaryTermQuotaStore(Protocol):
    """Keeps global glossary term quotas by code."""

    def find(self, code: str) -> GlobalGlossaryTermQuota | None: ...

    def save(self, item: GlobalGlossaryTermQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGlossaryTermQuota]: ...


@dataclass
class MemoryGlobalGlossaryTermQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGlossaryTermQuota]
    order: list[str]

    def find(self, code: str) -> GlobalGlossaryTermQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGlossaryTermQuota) -> None:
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

    def list(self) -> list[GlobalGlossaryTermQuota]:
        out: list[GlobalGlossaryTermQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_glossary_term_quota_store() -> GlobalGlossaryTermQuotaStore:
    return MemoryGlobalGlossaryTermQuotaStore(items={}, order=[])


@dataclass
class CachedGlobalGlossaryTermQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGlossaryTermQuotaStore
    entries: dict[str, GlobalGlossaryTermQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGlossaryTermQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGlossaryTermQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGlossaryTermQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGlossaryTermQuota]:
        return self.inner.list()


def new_cached_global_glossary_term_quota_store(
    inner: MemoryGlobalGlossaryTermQuotaStore,
    ttl: int,
    clock: Clock,
) -> GlobalGlossaryTermQuotaStore:
    return CachedGlobalGlossaryTermQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGlossaryTermQuotaQuery:
    """Selects global glossary term quotas. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGlossaryTermQuota) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGlossaryTermQuota]) -> list[GlobalGlossaryTermQuota]:
        matched: list[GlobalGlossaryTermQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_glossary_term_quotas(
    store: GlobalGlossaryTermQuotaStore,
    query: GlobalGlossaryTermQuotaQuery,
) -> list[GlobalGlossaryTermQuota]:
    return query.apply(store.list())


def normalize_global_glossary_term_quota_code(code: str) -> str:
    """Puts a global glossary term quota code in its canonical GGTQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GGTQ-"):
        return clean
    return f"GGTQ-{clean.replace(' ', '-')}"


def global_glossary_term_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def global_glossary_term_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58077.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58077.0:
            break
        spent += amount
        accepted += 1
    return accepted
