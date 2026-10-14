"""Manual throttle quotas: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.adjustment.connector_adjustment import ConnectorAdjustment
from acme_data.domains.ingestion.connector.adjustment.regional_connector_quota import (
    normalize_regional_connector_quota_code,
)
from acme_data.domains.ingestion.mapping.exception.mapping_score import normalize_mapping_score_code
from acme_data.domains.ingestion.mapping.exception.scheduled_mapping_manifest import ScheduledMappingManifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ManualThrottleQuotaStatus(StrEnum):
    """Where a manual throttle quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualThrottleQuota:
    """A manual throttle quota as the throttle team keeps it."""

    code: str
    title: str
    schema_version: int
    duration_minutes: int
    currency: str
    ends_at: int
    country: str
    revision: int
    status: ManualThrottleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualThrottleQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualThrottleQuotaStatus) -> bool:
        match self.status:
            case ManualThrottleQuotaStatus.REQUESTED:
                return next_ == ManualThrottleQuotaStatus.EXPIRED
            case ManualThrottleQuotaStatus.GRANTED:
                return next_ == ManualThrottleQuotaStatus.REVOKED or next_ == ManualThrottleQuotaStatus.EXPIRED
            case ManualThrottleQuotaStatus.REVOKED:
                match next_:
                    case ManualThrottleQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualThrottleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual throttle quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'manual throttle quota'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.duration_minutes) - float(self.revision), 2)

    def copy(self) -> ManualThrottleQuota:
        return ManualThrottleQuota(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            duration_minutes=self.duration_minutes,
            currency=self.currency,
            ends_at=self.ends_at,
            country=self.country,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_throttle_quota(code: str, title: str) -> ManualThrottleQuota:
    """Starts a manual throttle quota in status requested."""
    return ManualThrottleQuota(
        code=code,
        title=title,
        schema_version=0,
        duration_minutes=0,
        currency="",
        ends_at=0,
        country="",
        revision=0,
        status=ManualThrottleQuotaStatus.REQUESTED,
    )


class ManualThrottleQuotaRule(Protocol):
    """A rule a manual throttle quota must pass. Check returns its problems, or none."""

    def check(self, item: ManualThrottleQuota) -> list[str]: ...


@dataclass
class ManualThrottleQuotaRequiredCodeRule:
    message: str

    def check(self, item: ManualThrottleQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualThrottleQuotaRequiredCountryRule:
    message: str

    def check(self, item: ManualThrottleQuota) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualThrottleQuotaRequiredCurrencyRule:
    message: str

    def check(self, item: ManualThrottleQuota) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualThrottleQuotaRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualThrottleQuota) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ManualThrottleQuotaDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ManualThrottleQuota) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualThrottleQuotaCodePrefixRule:
    prefix: str

    def check(self, item: ManualThrottleQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualThrottleQuotaValidator:
    """Runs every rule of a manual throttle quota."""

    rules: list[ManualThrottleQuotaRule]

    def validate(self, item: ManualThrottleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualThrottleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualThrottleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_throttle_quota_validator() -> ManualThrottleQuotaValidator:
    return ManualThrottleQuotaValidator(
        rules=[ManualThrottleQuotaRequiredCodeRule(message="manual throttle quota needs an entry"), ManualThrottleQuotaRequiredCountryRule(message="manual throttle quota needs an entry"), ManualThrottleQuotaRequiredCurrencyRule(message="manual throttle quota needs a value"), ManualThrottleQuotaRevisionRangeRule(min=1000, max=1000), ManualThrottleQuotaDurationMinutesRangeRule(min=64, max=86400), ManualThrottleQuotaCodePrefixRule(prefix="OPS")],
    )


class ManualThrottleQuotaStore(Protocol):
    """Keeps manual throttle quotas by code."""

    def find(self, code: str) -> ManualThrottleQuota | None: ...

    def save(self, item: ManualThrottleQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualThrottleQuota]: ...


@dataclass
class MemoryManualThrottleQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualThrottleQuota]
    order: list[str]

    def find(self, code: str) -> ManualThrottleQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualThrottleQuota) -> None:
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

    def list(self) -> list[ManualThrottleQuota]:
        out: list[ManualThrottleQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_throttle_quota_store() -> ManualThrottleQuotaStore:
    return MemoryManualThrottleQuotaStore(items={}, order=[])


@dataclass
class CachedManualThrottleQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualThrottleQuotaStore
    entries: dict[str, ManualThrottleQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualThrottleQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualThrottleQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualThrottleQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualThrottleQuota]:
        return self.inner.list()


def new_cached_manual_throttle_quota_store(
    inner: MemoryManualThrottleQuotaStore,
    ttl: int,
    clock: Clock,
) -> ManualThrottleQuotaStore:
    return CachedManualThrottleQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualThrottleQuotaQuery:
    """Selects manual throttle quotas. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualThrottleQuota) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualThrottleQuota]) -> list[ManualThrottleQuota]:
        matched: list[ManualThrottleQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_throttle_quotas(
    store: ManualThrottleQuotaStore,
    query: ManualThrottleQuotaQuery,
) -> list[ManualThrottleQuota]:
    return query.apply(store.list())


class ManualThrottleQuotaFactor(Protocol):
    """One step of the manual throttle quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualThrottleQuota, value: float) -> float: ...


@dataclass
class PercentManualThrottleQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualThrottleQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualThrottleQuotaEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ManualThrottleQuota, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapManualThrottleQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualThrottleQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualThrottleQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualThrottleQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualThrottleQuotaEngine:
    """Runs the manual throttle quota steps in order and keeps a trace of each."""

    steps: list[ManualThrottleQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualThrottleQuota) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualThrottleQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_throttle_quota_engine() -> ManualThrottleQuotaEngine:
    return ManualThrottleQuotaEngine(
        steps=[PercentManualThrottleQuotaAdjuster(percent=22.1), ManualThrottleQuotaEndsAtOffsetAdjuster(weight=1.53), CapManualThrottleQuotaAdjuster(cap=43235.0), MinimumManualThrottleQuotaAdjuster(minimum=36.2)],
        trace=[],
        floor=1.5,
        ceiling=2986.5,
    )


@dataclass
class ManualThrottleQuotaView:
    """How screens and exports show a manual throttle quota."""

    code: str
    title_text: str
    schema_version: str
    duration_minutes: str
    currency: str
    ends_at: str
    country_text: str
    revision: str
    status_label: str


def to_manual_throttle_quota_view(item: ManualThrottleQuota) -> ManualThrottleQuotaView:
    return ManualThrottleQuotaView(
        code=item.code,
        title_text=item.title,
        schema_version=str(item.schema_version),
        duration_minutes=str(item.duration_minutes),
        currency=truncate(item.currency, 40),
        ends_at=str(item.ends_at),
        country_text=item.country,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_manual_throttle_quota_views(items: list[ManualThrottleQuota]) -> list[ManualThrottleQuotaView]:
    views: list[ManualThrottleQuotaView] = []
    for item in items:
        views.append(to_manual_throttle_quota_view(item))
    return views


def sum_manual_throttle_quota_view(view: ManualThrottleQuotaView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_schema_version) + float(parsed_duration_minutes) + float(parsed_ends_at)


@dataclass
class ManualThrottleQuotaService:
    """Moves manual throttle quotas through their life cycle and keeps a journal of what it did."""

    store: ManualThrottleQuotaStore
    validator: ManualThrottleQuotaValidator
    clock: Clock
    journal: list[str]
    engine: ManualThrottleQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual throttle quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualThrottleQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual throttle quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualThrottleQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual throttle quota {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_throttle_quota_service(store: ManualThrottleQuotaStore, clock: Clock) -> ManualThrottleQuotaService:
    return ManualThrottleQuotaService(
        store=store,
        validator=default_manual_throttle_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_throttle_quota_engine(),
    )


def merge_manual_throttle_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_throttle_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_connector_adjustments_for_quota(items: list[ConnectorAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_manual_throttle_quotas_from_adjustment(items: list[ConnectorAdjustment]) -> list[ManualThrottleQuota]:
    out: list[ManualThrottleQuota] = []
    for item in items:
        derived = new_manual_throttle_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_manual_throttle_quota(item: ManualThrottleQuota) -> str:
    return normalize_regional_connector_quota_code(item.code)


def summarize_scheduled_mapping_manifests_for_quota(items: list[ScheduledMappingManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_manual_throttle_quotas_from_manifest(items: list[ScheduledMappingManifest]) -> list[ManualThrottleQuota]:
    out: list[ManualThrottleQuota] = []
    for item in items:
        derived = new_manual_throttle_quota(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_manual_throttle_quota(item: ManualThrottleQuota) -> str:
    return normalize_mapping_score_code(item.code)
