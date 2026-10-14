"""Exposure mappings: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ExposureMappingStatus(StrEnum):
    """Where a exposure mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExposureMapping:
    """One exposure mapping, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    channel: str
    feature_name: str
    timezone: str
    threshold: float
    null_ratio: float
    checksum: str
    expires_at: int
    score: float
    status: ExposureMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExposureMappingStatus) -> bool:
        match self.status:
            case ExposureMappingStatus.OPEN:
                return next_ == ExposureMappingStatus.REOPENED or next_ == ExposureMappingStatus.ARCHIVED
            case ExposureMappingStatus.IN_REVIEW:
                match next_:
                    case ExposureMappingStatus.RESOLVED:
                        return True
                return False
            case ExposureMappingStatus.RESOLVED:
                return next_ == ExposureMappingStatus.ARCHIVED
            case ExposureMappingStatus.REOPENED:
                return next_ == ExposureMappingStatus.ARCHIVED
        return False

    def move_to(self, next_: ExposureMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.score + float(self.expires_at), 2)

    def copy(self) -> ExposureMapping:
        return ExposureMapping(
            code=self.code,
            name=self.name,
            region=self.region,
            channel=self.channel,
            feature_name=self.feature_name,
            timezone=self.timezone,
            threshold=self.threshold,
            null_ratio=self.null_ratio,
            checksum=self.checksum,
            expires_at=self.expires_at,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_exposure_mapping(code: str, name: str) -> ExposureMapping:
    """Starts a exposure mapping in status open."""
    return ExposureMapping(
        code=code,
        name=name,
        region="",
        channel="",
        feature_name="",
        timezone="",
        threshold=0.0,
        null_ratio=0.0,
        checksum="",
        expires_at=0,
        score=0.0,
        status=ExposureMappingStatus.OPEN,
    )


class ExposureMappingRule(Protocol):
    """A rule a exposure mapping must pass. Check returns its problems, or none."""

    def check(self, item: ExposureMapping) -> list[str]: ...


@dataclass
class ExposureMappingRequiredNameRule:
    message: str

    def check(self, item: ExposureMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureMappingCodeLengthRule:
    max_length: int

    def check(self, item: ExposureMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureMappingNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExposureMapping) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ExposureMappingNameLengthRule:
    max_length: int

    def check(self, item: ExposureMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureMappingAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExposureMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class ExposureMappingValidator:
    """Runs every rule of a exposure mapping."""

    rules: list[ExposureMappingRule]

    def validate(self, item: ExposureMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_mapping_validator() -> ExposureMappingValidator:
    return ExposureMappingValidator(
        rules=[ExposureMappingRequiredNameRule(message="exposure mapping needs a value"), ExposureMappingCodeLengthRule(max_length=3600), ExposureMappingNullRatioRangeRule(min=5.9, max=2918.6), ExposureMappingNameLengthRule(max_length=255), ExposureMappingAllowedNameRule(allowed=["global", "strict", "legacy"])],
    )


class ExposureMappingStore(Protocol):
    """Keeps exposure mappings by code."""

    def find(self, code: str) -> ExposureMapping | None: ...

    def save(self, item: ExposureMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureMapping]: ...


@dataclass
class MemoryExposureMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureMapping]
    order: list[str]

    def find(self, code: str) -> ExposureMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureMapping) -> None:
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

    def list(self) -> list[ExposureMapping]:
        out: list[ExposureMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_mapping_store() -> ExposureMappingStore:
    return MemoryExposureMappingStore(items={}, order=[])


@dataclass
class CachedExposureMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureMappingStore
    entries: dict[str, ExposureMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureMapping]:
        return self.inner.list()


def new_cached_exposure_mapping_store(
    inner: MemoryExposureMappingStore,
    ttl: int,
    clock: Clock,
) -> ExposureMappingStore:
    return CachedExposureMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureMappingQuery:
    """Selects exposure mappings. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureMapping) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureMapping]) -> list[ExposureMapping]:
        matched: list[ExposureMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_mappings(store: ExposureMappingStore, query: ExposureMappingQuery) -> list[ExposureMapping]:
    return query.apply(store.list())


class ExposureMappingFactor(Protocol):
    """One step of the exposure mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureMapping, value: float) -> float: ...


@dataclass
class RegionExposureMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ExposureMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExposureMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExposureMappingScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ExposureMapping, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedExposureMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExposureMappingEngine:
    """Runs the exposure mapping steps in order and keeps a trace of each."""

    steps: list[ExposureMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExposureMapping) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ExposureMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_exposure_mapping_engine(flags: Registry) -> ExposureMappingEngine:
    return ExposureMappingEngine(
        steps=[RegionExposureMappingAdjuster(factors={"west": 1.1, "south": 1.06, "east": 0.86}), TieredExposureMappingAdjuster(bounds=[2963.0, 5908.0, 5972.0], rates=[1.0, 0.81, 1.13]), ExposureMappingScoreOffsetAdjuster(weight=1.19), FlaggedExposureMappingAdjuster(flags=flags, flag="exposure-mapping-pending", percent=-0.2)],
        trace=[],
        floor=4.4,
        ceiling=57221.1,
    )


@dataclass
class ExposureMappingCoordinator:
    """Moves exposure mappings through their life cycle and keeps a journal of what it did."""

    store: ExposureMappingStore
    validator: ExposureMappingValidator
    clock: Clock
    journal: list[str]
    engine: ExposureMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureMappingStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureMappingStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure mapping {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_exposure_mapping_coordinator(
    store: ExposureMappingStore,
    clock: Clock,
    flags: Registry,
) -> ExposureMappingCoordinator:
    return ExposureMappingCoordinator(
        store=store,
        validator=default_exposure_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_mapping_engine(flags),
    )


def exposure_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_exposure_mapping_code(code: str) -> str:
    """Puts a exposure mapping code in its canonical EM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EM-"):
        return clean
    return f"EM-{clean.replace(' ', '-')}"
