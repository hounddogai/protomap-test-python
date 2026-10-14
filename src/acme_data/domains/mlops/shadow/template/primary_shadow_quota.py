"""Primary shadow quotas: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.draft.feature_view_draft import FeatureViewDraft
from acme_data.domains.mlops.feature_view.draft.feature_view_variance import normalize_feature_view_variance_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class PrimaryShadowQuotaStatus(StrEnum):
    """Where a primary shadow quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryShadowQuota:
    """One primary shadow quota, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    grace_days: int
    phone: str
    maximum: float
    partition: str
    batch_size: int
    ends_at: int
    title: str
    job_id: str
    status: PrimaryShadowQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryShadowQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryShadowQuotaStatus) -> bool:
        match self.status:
            case PrimaryShadowQuotaStatus.DRAFT:
                match next_:
                    case PrimaryShadowQuotaStatus.ACTIVE | PrimaryShadowQuotaStatus.SUSPENDED:
                        return True
                return False
            case PrimaryShadowQuotaStatus.PENDING:
                return next_ == PrimaryShadowQuotaStatus.CLOSED
            case PrimaryShadowQuotaStatus.ACTIVE:
                match next_:
                    case PrimaryShadowQuotaStatus.SUSPENDED:
                        return True
                return False
            case PrimaryShadowQuotaStatus.SUSPENDED:
                return next_ == PrimaryShadowQuotaStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryShadowQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary shadow quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(float(self.ends_at) - float(self.grace_days), 2)

    def copy(self) -> PrimaryShadowQuota:
        return PrimaryShadowQuota(
            code=self.code,
            label=self.label,
            retries=self.retries,
            grace_days=self.grace_days,
            phone=self.phone,
            maximum=self.maximum,
            partition=self.partition,
            batch_size=self.batch_size,
            ends_at=self.ends_at,
            title=self.title,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_shadow_quota(code: str, label: str) -> PrimaryShadowQuota:
    """Starts a primary shadow quota in status draft."""
    return PrimaryShadowQuota(
        code=code,
        label=label,
        retries=0,
        grace_days=0,
        phone="",
        maximum=0.0,
        partition="",
        batch_size=0,
        ends_at=0,
        title="",
        job_id="",
        status=PrimaryShadowQuotaStatus.DRAFT,
    )


class PrimaryShadowQuotaRule(Protocol):
    """A rule a primary shadow quota must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryShadowQuota) -> list[str]: ...


@dataclass
class PrimaryShadowQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryShadowQuota) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryShadowQuotaRequiredLabelRule:
    message: str

    def check(self, item: PrimaryShadowQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryShadowQuotaPhoneLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowQuota) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowQuotaPartitionLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowQuota) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryShadowQuota) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryShadowQuotaCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryShadowQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryShadowQuotaValidator:
    """Runs every rule of a primary shadow quota."""

    rules: list[PrimaryShadowQuotaRule]

    def validate(self, item: PrimaryShadowQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryShadowQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryShadowQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_shadow_quota_validator() -> PrimaryShadowQuotaValidator:
    return PrimaryShadowQuotaValidator(
        rules=[PrimaryShadowQuotaRetriesRangeRule(min=32, max=255), PrimaryShadowQuotaRequiredLabelRule(message="primary shadow quota needs an entry"), PrimaryShadowQuotaPhoneLengthRule(max_length=16), PrimaryShadowQuotaPartitionLengthRule(max_length=32), PrimaryShadowQuotaGraceDaysRangeRule(min=64, max=120), PrimaryShadowQuotaCodePrefixRule(prefix="Q")],
    )


class PrimaryShadowQuotaStore(Protocol):
    """Keeps primary shadow quotas by code."""

    def find(self, code: str) -> PrimaryShadowQuota | None: ...

    def save(self, item: PrimaryShadowQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryShadowQuota]: ...


@dataclass
class MemoryPrimaryShadowQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryShadowQuota]
    order: list[str]

    def find(self, code: str) -> PrimaryShadowQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryShadowQuota) -> None:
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

    def list(self) -> list[PrimaryShadowQuota]:
        out: list[PrimaryShadowQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_shadow_quota_store() -> PrimaryShadowQuotaStore:
    return MemoryPrimaryShadowQuotaStore(items={}, order=[])


@dataclass
class CachedPrimaryShadowQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryShadowQuotaStore
    entries: dict[str, PrimaryShadowQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryShadowQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryShadowQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryShadowQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryShadowQuota]:
        return self.inner.list()


def new_cached_primary_shadow_quota_store(
    inner: MemoryPrimaryShadowQuotaStore,
    ttl: int,
    clock: Clock,
) -> PrimaryShadowQuotaStore:
    return CachedPrimaryShadowQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryShadowQuotaQuery:
    """Selects primary shadow quotas. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryShadowQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryShadowQuota]) -> list[PrimaryShadowQuota]:
        matched: list[PrimaryShadowQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_shadow_quotas(
    store: PrimaryShadowQuotaStore,
    query: PrimaryShadowQuotaQuery,
) -> list[PrimaryShadowQuota]:
    return query.apply(store.list())


class PrimaryShadowQuotaModifier(Protocol):
    """One step of the primary shadow quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryShadowQuota, value: float) -> float: ...


@dataclass
class PercentPrimaryShadowQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryShadowQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryShadowQuotaRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: PrimaryShadowQuota, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class LabelPrimaryShadowQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryShadowQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPrimaryShadowQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryShadowQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryShadowQuotaEngine:
    """Runs the primary shadow quota steps in order and keeps a trace of each."""

    steps: list[PrimaryShadowQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryShadowQuota) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryShadowQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_shadow_quota_engine() -> PrimaryShadowQuotaEngine:
    return PrimaryShadowQuotaEngine(
        steps=[PercentPrimaryShadowQuotaAdjuster(percent=-2.3), PrimaryShadowQuotaRetriesOffsetAdjuster(weight=0.71), LabelPrimaryShadowQuotaAdjuster(factors={"north": 0.9}), CapPrimaryShadowQuotaAdjuster(cap=7156.0)],
        trace=[],
        floor=4.0,
        ceiling=38380.0,
    )


@dataclass
class PrimaryShadowQuotaWorkflow:
    """Moves primary shadow quotas through their life cycle and keeps a journal of what it did."""

    store: PrimaryShadowQuotaStore
    validator: PrimaryShadowQuotaValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryShadowQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryShadowQuotaStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryShadowQuotaStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow quota {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_shadow_quota_workflow(store: PrimaryShadowQuotaStore, clock: Clock) -> PrimaryShadowQuotaWorkflow:
    return PrimaryShadowQuotaWorkflow(
        store=store,
        validator=default_primary_shadow_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_shadow_quota_engine(),
    )


def primary_shadow_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def primary_shadow_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71596.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71596.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_shadow_quota_code(code: str) -> str:
    """Puts a primary shadow quota code in its canonical PSQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSQ-"):
        return clean
    return f"PSQ-{clean.replace(' ', '-')}"


def merge_primary_shadow_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_feature_view_drafts_for_quota(items: list[FeatureViewDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_primary_shadow_quotas_from_draft(items: list[FeatureViewDraft]) -> list[PrimaryShadowQuota]:
    out: list[PrimaryShadowQuota] = []
    for item in items:
        derived = new_primary_shadow_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_primary_shadow_quota(item: PrimaryShadowQuota) -> str:
    return normalize_feature_view_variance_code(item.code)
