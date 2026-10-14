"""Capped connector quotas: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.estimate.fallback_mapping_tier import FallbackMappingTier
from acme_data.domains.ingestion.mapping.estimate.global_mapping_estimate import classify_global_mapping_estimate
from acme_data.domains.ingestion.sync_run.estimate.fallback_sync_run_request import FallbackSyncRunRequest
from acme_data.domains.ingestion.sync_run.estimate.sync_run_estimate import sync_run_estimate_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class CappedConnectorQuotaStatus(StrEnum):
    """Where a capped connector quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedConnectorQuota:
    """One capped connector quota, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    retries: int
    timezone: str
    priority: int
    column: str
    status: CappedConnectorQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConnectorQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedConnectorQuotaStatus) -> bool:
        match self.status:
            case CappedConnectorQuotaStatus.REQUESTED:
                return next_ == CappedConnectorQuotaStatus.GRANTED
            case CappedConnectorQuotaStatus.GRANTED:
                return next_ == CappedConnectorQuotaStatus.EXPIRED
            case CappedConnectorQuotaStatus.REVOKED:
                return next_ == CappedConnectorQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: CappedConnectorQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped connector quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(float(self.priority) - self.cost, 2)

    def copy(self) -> CappedConnectorQuota:
        return CappedConnectorQuota(
            code=self.code,
            title=self.title,
            cost=self.cost,
            retries=self.retries,
            timezone=self.timezone,
            priority=self.priority,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_connector_quota(code: str, title: str) -> CappedConnectorQuota:
    """Starts a capped connector quota in status requested."""
    return CappedConnectorQuota(
        code=code,
        title=title,
        cost=0.0,
        retries=0,
        timezone="",
        priority=0,
        column="",
        status=CappedConnectorQuotaStatus.REQUESTED,
    )


class CappedConnectorQuotaRule(Protocol):
    """A rule a capped connector quota must pass. Check returns its problems, or none."""

    def check(self, item: CappedConnectorQuota) -> list[str]: ...


@dataclass
class CappedConnectorQuotaRequiredCodeRule:
    message: str

    def check(self, item: CappedConnectorQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConnectorQuotaRequiredColumnRule:
    message: str

    def check(self, item: CappedConnectorQuota) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConnectorQuotaCodePrefixRule:
    prefix: str

    def check(self, item: CappedConnectorQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedConnectorQuotaRequiredTimezoneRule:
    message: str

    def check(self, item: CappedConnectorQuota) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConnectorQuotaRequiredTitleRule:
    message: str

    def check(self, item: CappedConnectorQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConnectorQuotaValidator:
    """Runs every rule of a capped connector quota."""

    rules: list[CappedConnectorQuotaRule]

    def validate(self, item: CappedConnectorQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedConnectorQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedConnectorQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_connector_quota_validator() -> CappedConnectorQuotaValidator:
    return CappedConnectorQuotaValidator(
        rules=[CappedConnectorQuotaRequiredCodeRule(message="capped connector quota needs a value"), CappedConnectorQuotaRequiredColumnRule(message="capped connector quota needs a value"), CappedConnectorQuotaCodePrefixRule(prefix="OPS"), CappedConnectorQuotaRequiredTimezoneRule(message="capped connector quota needs a value"), CappedConnectorQuotaRequiredTitleRule(message="capped connector quota needs a value")],
    )


class CappedConnectorQuotaStore(Protocol):
    """Keeps capped connector quotas by code."""

    def find(self, code: str) -> CappedConnectorQuota | None: ...

    def save(self, item: CappedConnectorQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedConnectorQuota]: ...


@dataclass
class MemoryCappedConnectorQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedConnectorQuota]
    order: list[str]

    def find(self, code: str) -> CappedConnectorQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedConnectorQuota) -> None:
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

    def list(self) -> list[CappedConnectorQuota]:
        out: list[CappedConnectorQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_connector_quota_store() -> CappedConnectorQuotaStore:
    return MemoryCappedConnectorQuotaStore(items={}, order=[])


@dataclass
class CachedCappedConnectorQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedConnectorQuotaStore
    entries: dict[str, CappedConnectorQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedConnectorQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedConnectorQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedConnectorQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedConnectorQuota]:
        return self.inner.list()


def new_cached_capped_connector_quota_store(
    inner: MemoryCappedConnectorQuotaStore,
    ttl: int,
    clock: Clock,
) -> CappedConnectorQuotaStore:
    return CachedCappedConnectorQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedConnectorQuotaQuery:
    """Selects capped connector quotas. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedConnectorQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedConnectorQuota]) -> list[CappedConnectorQuota]:
        matched: list[CappedConnectorQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_connector_quotas(
    store: CappedConnectorQuotaStore,
    query: CappedConnectorQuotaQuery,
) -> list[CappedConnectorQuota]:
    return query.apply(store.list())


class CappedConnectorQuotaModifier(Protocol):
    """One step of the capped connector quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedConnectorQuota, value: float) -> float: ...


@dataclass
class PercentCappedConnectorQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedConnectorQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleCappedConnectorQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedConnectorQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedConnectorQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedConnectorQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedConnectorQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedConnectorQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedConnectorQuotaEngine:
    """Runs the capped connector quota steps in order and keeps a trace of each."""

    steps: list[CappedConnectorQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedConnectorQuota) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedConnectorQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_connector_quota_engine(flags: Registry) -> CappedConnectorQuotaEngine:
    return CappedConnectorQuotaEngine(
        steps=[PercentCappedConnectorQuotaAdjuster(percent=-12.1), TitleCappedConnectorQuotaAdjuster(factors={"east": 1.31}), FlaggedCappedConnectorQuotaAdjuster(flags=flags, flag="capped-connector-quota-capped", percent=-1.6), TieredCappedConnectorQuotaAdjuster(bounds=[4791.0, 9709.0], rates=[0.82, 0.91])],
        trace=[],
        floor=2.0,
        ceiling=63940.4,
    )


@dataclass
class CappedConnectorQuotaDesk:
    """Moves capped connector quotas through their life cycle and keeps a journal of what it did."""

    store: CappedConnectorQuotaStore
    validator: CappedConnectorQuotaValidator
    clock: Clock
    journal: list[str]
    engine: CappedConnectorQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped connector quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedConnectorQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped connector quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedConnectorQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped connector quota {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_capped_connector_quota_desk(
    store: CappedConnectorQuotaStore,
    clock: Clock,
    flags: Registry,
) -> CappedConnectorQuotaDesk:
    return CappedConnectorQuotaDesk(
        store=store,
        validator=default_capped_connector_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_connector_quota_engine(flags),
    )


def capped_connector_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_capped_connector_quota_code(code: str) -> str:
    """Puts a capped connector quota code in its canonical CCQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCQ-"):
        return clean
    return f"CCQ-{clean.replace(' ', '-')}"


def summarize_fallback_sync_run_requests_for_quota(items: list[FallbackSyncRunRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_capped_connector_quotas_from_request(items: list[FallbackSyncRunRequest]) -> list[CappedConnectorQuota]:
    out: list[CappedConnectorQuota] = []
    for item in items:
        derived = new_capped_connector_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_capped_connector_quota(item: CappedConnectorQuota) -> str:
    return sync_run_estimate_bucket(item.adjusted_total())


def summarize_fallback_mapping_tiers_for_quota(items: list[FallbackMappingTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_capped_connector_quotas_from_tier(items: list[FallbackMappingTier]) -> list[CappedConnectorQuota]:
    out: list[CappedConnectorQuota] = []
    for item in items:
        derived = new_capped_connector_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_capped_connector_quota_extra(item: CappedConnectorQuota) -> str:
    return classify_global_mapping_estimate(item.adjusted_total())
