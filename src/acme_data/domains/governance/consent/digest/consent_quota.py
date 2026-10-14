"""Consent quotas: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ConsentQuotaStatus(StrEnum):
    """Where a consent quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsentQuota:
    """One consent quota, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    owner_id: str
    owner_team: str
    status: ConsentQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsentQuotaStatus) -> bool:
        match self.status:
            case ConsentQuotaStatus.OPEN:
                match next_:
                    case ConsentQuotaStatus.REOPENED:
                        return True
                return False
            case ConsentQuotaStatus.IN_REVIEW:
                match next_:
                    case ConsentQuotaStatus.RESOLVED | ConsentQuotaStatus.REOPENED:
                        return True
                return False
            case ConsentQuotaStatus.RESOLVED:
                return next_ == ConsentQuotaStatus.REOPENED or next_ == ConsentQuotaStatus.ARCHIVED
            case ConsentQuotaStatus.REOPENED:
                return next_ == ConsentQuotaStatus.ARCHIVED
        return False

    def move_to(self, next_: ConsentQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> ConsentQuota:
        return ConsentQuota(
            code=self.code,
            label=self.label,
            version=self.version,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_consent_quota(code: str, label: str) -> ConsentQuota:
    """Starts a consent quota in status open."""
    return ConsentQuota(
        code=code,
        label=label,
        version=0,
        owner_id="",
        owner_team="",
        status=ConsentQuotaStatus.OPEN,
    )


class ConsentQuotaRule(Protocol):
    """A rule a consent quota must pass. Check returns its problems, or none."""

    def check(self, item: ConsentQuota) -> list[str]: ...


@dataclass
class ConsentQuotaCodeLengthRule:
    max_length: int

    def check(self, item: ConsentQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentQuotaLabelLengthRule:
    max_length: int

    def check(self, item: ConsentQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentQuotaCodePrefixRule:
    prefix: str

    def check(self, item: ConsentQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentQuotaValidator:
    """Runs every rule of a consent quota."""

    rules: list[ConsentQuotaRule]

    def validate(self, item: ConsentQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_quota_validator() -> ConsentQuotaValidator:
    return ConsentQuotaValidator(
        rules=[ConsentQuotaCodeLengthRule(max_length=1000), ConsentQuotaLabelLengthRule(max_length=255), ConsentQuotaCodePrefixRule(prefix="X")],
    )


class ConsentQuotaStore(Protocol):
    """Keeps consent quotas by code."""

    def find(self, code: str) -> ConsentQuota | None: ...

    def save(self, item: ConsentQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentQuota]: ...


@dataclass
class MemoryConsentQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentQuota]
    order: list[str]

    def find(self, code: str) -> ConsentQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentQuota) -> None:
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

    def list(self) -> list[ConsentQuota]:
        out: list[ConsentQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_quota_store() -> ConsentQuotaStore:
    return MemoryConsentQuotaStore(items={}, order=[])


@dataclass
class CachedConsentQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentQuotaStore
    entries: dict[str, ConsentQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentQuota]:
        return self.inner.list()


def new_cached_consent_quota_store(inner: MemoryConsentQuotaStore, ttl: int, clock: Clock) -> ConsentQuotaStore:
    return CachedConsentQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentQuotaQuery:
    """Selects consent quotas. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentQuota]) -> list[ConsentQuota]:
        matched: list[ConsentQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_quotas(store: ConsentQuotaStore, query: ConsentQuotaQuery) -> list[ConsentQuota]:
    return query.apply(store.list())


class ConsentQuotaStep(Protocol):
    """One step of the consent quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentQuota, value: float) -> float: ...


@dataclass
class TieredConsentQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsentQuotaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ConsentQuota, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CapConsentQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentConsentQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedConsentQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentQuotaEngine:
    """Runs the consent quota steps in order and keeps a trace of each."""

    steps: list[ConsentQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsentQuota) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consent_quota_engine(flags: Registry) -> ConsentQuotaEngine:
    return ConsentQuotaEngine(
        steps=[TieredConsentQuotaAdjuster(bounds=[2471.0, 3396.0, 7426.0, 8385.0], rates=[0.83, 0.97, 0.94, 1.1]), ConsentQuotaVersionOffsetAdjuster(weight=0.22), CapConsentQuotaAdjuster(cap=33385.0), PercentConsentQuotaAdjuster(percent=11.1), FlaggedConsentQuotaAdjuster(flags=flags, flag="consent-quota-rolling", percent=-0.7)],
        trace=[],
        floor=0.4,
        ceiling=20543.6,
    )


def consent_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consent_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_consent_quota_code(code: str) -> str:
    """Puts a consent quota code in its canonical CQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CQ-"):
        return clean
    return f"CQ-{clean.replace(' ', '-')}"
