"""Regional domain quotas: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalDomainQuotaStatus(StrEnum):
    """Where a regional domain quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalDomainQuota:
    """The record of a regional domain quota and its current status."""

    code: str
    title: str
    retries: int
    region: str
    sample_rate: float
    expires_at: int
    name: str
    amount: float
    version: int
    status: RegionalDomainQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDomainQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalDomainQuotaStatus) -> bool:
        match self.status:
            case RegionalDomainQuotaStatus.CREATED:
                return next_ == RegionalDomainQuotaStatus.PUBLISHED or next_ == RegionalDomainQuotaStatus.RETIRED
            case RegionalDomainQuotaStatus.VALIDATED:
                return next_ == RegionalDomainQuotaStatus.PUBLISHED
            case RegionalDomainQuotaStatus.PUBLISHED:
                match next_:
                    case RegionalDomainQuotaStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDomainQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional domain quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'regional domain quota'} {self.code}"

    def net_volume(self) -> float:
        return round(self.amount + float(self.retries), 2)

    def copy(self) -> RegionalDomainQuota:
        return RegionalDomainQuota(
            code=self.code,
            title=self.title,
            retries=self.retries,
            region=self.region,
            sample_rate=self.sample_rate,
            expires_at=self.expires_at,
            name=self.name,
            amount=self.amount,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_domain_quota(code: str, title: str) -> RegionalDomainQuota:
    """Starts a regional domain quota in status created."""
    return RegionalDomainQuota(
        code=code,
        title=title,
        retries=0,
        region="",
        sample_rate=0.0,
        expires_at=0,
        name="",
        amount=0.0,
        version=0,
        status=RegionalDomainQuotaStatus.CREATED,
    )


class RegionalDomainQuotaRule(Protocol):
    """A rule a regional domain quota must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDomainQuota) -> list[str]: ...


@dataclass
class RegionalDomainQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalDomainQuota) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDomainQuotaCodeLengthRule:
    max_length: int

    def check(self, item: RegionalDomainQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDomainQuotaSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalDomainQuota) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDomainQuotaRequiredRegionRule:
    message: str

    def check(self, item: RegionalDomainQuota) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDomainQuotaExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalDomainQuota) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDomainQuotaRegionLengthRule:
    max_length: int

    def check(self, item: RegionalDomainQuota) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDomainQuotaValidator:
    """Runs every rule of a regional domain quota."""

    rules: list[RegionalDomainQuotaRule]

    def validate(self, item: RegionalDomainQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalDomainQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDomainQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_domain_quota_validator() -> RegionalDomainQuotaValidator:
    return RegionalDomainQuotaValidator(
        rules=[RegionalDomainQuotaRetriesRangeRule(min=64, max=86400), RegionalDomainQuotaCodeLengthRule(max_length=1000), RegionalDomainQuotaSampleRateRangeRule(min=1.8, max=2078.5), RegionalDomainQuotaRequiredRegionRule(message="regional domain quota needs a value"), RegionalDomainQuotaExpiresAtRangeRule(min=1000, max=86400), RegionalDomainQuotaRegionLengthRule(max_length=255)],
    )


class RegionalDomainQuotaStore(Protocol):
    """Keeps regional domain quotas by code."""

    def find(self, code: str) -> RegionalDomainQuota | None: ...

    def save(self, item: RegionalDomainQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDomainQuota]: ...


@dataclass
class MemoryRegionalDomainQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDomainQuota]
    order: list[str]

    def find(self, code: str) -> RegionalDomainQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDomainQuota) -> None:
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

    def list(self) -> list[RegionalDomainQuota]:
        out: list[RegionalDomainQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_domain_quota_store() -> RegionalDomainQuotaStore:
    return MemoryRegionalDomainQuotaStore(items={}, order=[])


@dataclass
class CachedRegionalDomainQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDomainQuotaStore
    entries: dict[str, RegionalDomainQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDomainQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDomainQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDomainQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDomainQuota]:
        return self.inner.list()


def new_cached_regional_domain_quota_store(
    inner: MemoryRegionalDomainQuotaStore,
    ttl: int,
    clock: Clock,
) -> RegionalDomainQuotaStore:
    return CachedRegionalDomainQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDomainQuotaQuery:
    """Selects regional domain quotas. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDomainQuota) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDomainQuota]) -> list[RegionalDomainQuota]:
        matched: list[RegionalDomainQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_domain_quotas(
    store: RegionalDomainQuotaStore,
    query: RegionalDomainQuotaQuery,
) -> list[RegionalDomainQuota]:
    return query.apply(store.list())


@dataclass
class RegionalDomainQuotaReport:
    """Totals of regional domain quotas by region."""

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


def build_regional_domain_quota_report(
    title: str,
    items: list[RegionalDomainQuota],
    clock: Clock,
) -> RegionalDomainQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalDomainQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalDomainQuotaWorkflow:
    """Moves regional domain quotas through their life cycle and keeps a journal of what it did."""

    store: RegionalDomainQuotaStore
    validator: RegionalDomainQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional domain quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalDomainQuotaStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional domain quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalDomainQuotaStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_regional_domain_quota_workflow(
    store: RegionalDomainQuotaStore,
    clock: Clock,
) -> RegionalDomainQuotaWorkflow:
    return RegionalDomainQuotaWorkflow(
        store=store,
        validator=default_regional_domain_quota_validator(),
        clock=clock,
        journal=[],
    )


def normalize_regional_domain_quota_code(code: str) -> str:
    """Puts a regional domain quota code in its canonical RDQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDQ-"):
        return clean
    return f"RDQ-{clean.replace(' ', '-')}"


def regional_domain_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_domain_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_regional_domain_quota(score: float) -> str:
    """Names the band a regional domain quota score falls in."""
    if score < 38.4:
        return "high"
    if score < 66.1:
        return "low"
    if score < 78.4:
        return "minimal"
    if score < 79.0:
        return "critical"
    return "medium"
