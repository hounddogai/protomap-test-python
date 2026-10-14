"""Legacy deployment scores: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LegacyDeploymentScoreStatus(StrEnum):
    """Where a legacy deployment score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyDeploymentScore:
    """The record of a legacy deployment score and its current status."""

    code: str
    label: str
    floor_value: float
    currency: str
    partition: str
    external_ref: str
    dataset_id: str
    job_id: str
    sequence: int
    ends_at: int
    status: LegacyDeploymentScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDeploymentScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyDeploymentScoreStatus) -> bool:
        match self.status:
            case LegacyDeploymentScoreStatus.REQUESTED:
                match next_:
                    case LegacyDeploymentScoreStatus.GRANTED:
                        return True
                return False
            case LegacyDeploymentScoreStatus.GRANTED:
                match next_:
                    case LegacyDeploymentScoreStatus.REVOKED:
                        return True
                return False
            case LegacyDeploymentScoreStatus.REVOKED:
                match next_:
                    case LegacyDeploymentScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDeploymentScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy deployment score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'legacy deployment score'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.ends_at) - self.floor_value, 2)

    def copy(self) -> LegacyDeploymentScore:
        return LegacyDeploymentScore(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            currency=self.currency,
            partition=self.partition,
            external_ref=self.external_ref,
            dataset_id=self.dataset_id,
            job_id=self.job_id,
            sequence=self.sequence,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_deployment_score(code: str, label: str) -> LegacyDeploymentScore:
    """Starts a legacy deployment score in status requested."""
    return LegacyDeploymentScore(
        code=code,
        label=label,
        floor_value=0.0,
        currency="",
        partition="",
        external_ref="",
        dataset_id="",
        job_id="",
        sequence=0,
        ends_at=0,
        status=LegacyDeploymentScoreStatus.REQUESTED,
    )


class LegacyDeploymentScoreRule(Protocol):
    """A rule a legacy deployment score must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDeploymentScore) -> list[str]: ...


@dataclass
class LegacyDeploymentScoreRequiredPartitionRule:
    message: str

    def check(self, item: LegacyDeploymentScore) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDeploymentScoreCurrencyLengthRule:
    max_length: int

    def check(self, item: LegacyDeploymentScore) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeploymentScoreCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDeploymentScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDeploymentScorePartitionLengthRule:
    max_length: int

    def check(self, item: LegacyDeploymentScore) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeploymentScoreAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyDeploymentScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class LegacyDeploymentScoreValidator:
    """Runs every rule of a legacy deployment score."""

    rules: list[LegacyDeploymentScoreRule]

    def validate(self, item: LegacyDeploymentScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDeploymentScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDeploymentScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_deployment_score_validator() -> LegacyDeploymentScoreValidator:
    return LegacyDeploymentScoreValidator(
        rules=[LegacyDeploymentScoreRequiredPartitionRule(message="legacy deployment score needs a value"), LegacyDeploymentScoreCurrencyLengthRule(max_length=80), LegacyDeploymentScoreCodePrefixRule(prefix="REF"), LegacyDeploymentScorePartitionLengthRule(max_length=32), LegacyDeploymentScoreAllowedLabelRule(allowed=["fallback"])],
    )


class LegacyDeploymentScoreStore(Protocol):
    """Keeps legacy deployment scores by code."""

    def find(self, code: str) -> LegacyDeploymentScore | None: ...

    def save(self, item: LegacyDeploymentScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDeploymentScore]: ...


@dataclass
class MemoryLegacyDeploymentScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDeploymentScore]
    order: list[str]

    def find(self, code: str) -> LegacyDeploymentScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDeploymentScore) -> None:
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

    def list(self) -> list[LegacyDeploymentScore]:
        out: list[LegacyDeploymentScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_deployment_score_store() -> LegacyDeploymentScoreStore:
    return MemoryLegacyDeploymentScoreStore(items={}, order=[])


@dataclass
class CachedLegacyDeploymentScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDeploymentScoreStore
    entries: dict[str, LegacyDeploymentScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDeploymentScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDeploymentScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDeploymentScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDeploymentScore]:
        return self.inner.list()


def new_cached_legacy_deployment_score_store(
    inner: MemoryLegacyDeploymentScoreStore,
    ttl: int,
    clock: Clock,
) -> LegacyDeploymentScoreStore:
    return CachedLegacyDeploymentScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDeploymentScoreQuery:
    """Selects legacy deployment scores. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDeploymentScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDeploymentScore]) -> list[LegacyDeploymentScore]:
        matched: list[LegacyDeploymentScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_deployment_scores(
    store: LegacyDeploymentScoreStore,
    query: LegacyDeploymentScoreQuery,
) -> list[LegacyDeploymentScore]:
    return query.apply(store.list())


class LegacyDeploymentScoreFactor(Protocol):
    """One step of the legacy deployment score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDeploymentScore, value: float) -> float: ...


@dataclass
class LegacyDeploymentScoreFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: LegacyDeploymentScore, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapLegacyDeploymentScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyDeploymentScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyDeploymentScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDeploymentScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyDeploymentScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyDeploymentScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLegacyDeploymentScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyDeploymentScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyDeploymentScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyDeploymentScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyDeploymentScoreEngine:
    """Runs the legacy deployment score steps in order and keeps a trace of each."""

    steps: list[LegacyDeploymentScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyDeploymentScore) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[LegacyDeploymentScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_deployment_score_engine(flags: Registry) -> LegacyDeploymentScoreEngine:
    return LegacyDeploymentScoreEngine(
        steps=[LegacyDeploymentScoreFloorValueOffsetAdjuster(weight=0.32), CapLegacyDeploymentScoreAdjuster(cap=48649.0), TieredLegacyDeploymentScoreAdjuster(bounds=[1027.0, 8969.0], rates=[1.17, 0.96]), RoundingLegacyDeploymentScoreAdjuster(step=5.0), MinimumLegacyDeploymentScoreAdjuster(minimum=28.9), FlaggedLegacyDeploymentScoreAdjuster(flags=flags, flag="legacy-deployment-score-global", percent=0.8)],
        trace=[],
        floor=1.0,
        ceiling=53447.2,
    )


@dataclass
class LegacyDeploymentScoreView:
    """How screens and exports show a legacy deployment score."""

    code: str
    label: str
    floor_value: str
    currency: str
    partition: str
    external_ref: str
    dataset_id: str
    job_id: str
    sequence: str
    ends_at_text: str
    status_label: str


def to_legacy_deployment_score_view(item: LegacyDeploymentScore) -> LegacyDeploymentScoreView:
    return LegacyDeploymentScoreView(
        code=item.code,
        label=item.label,
        floor_value=format(item.floor_value, ".2f"),
        currency=truncate(item.currency, 120),
        partition=item.partition,
        external_ref=item.external_ref,
        dataset_id=item.dataset_id,
        job_id=item.job_id,
        sequence=str(item.sequence),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_deployment_score_views(items: list[LegacyDeploymentScore]) -> list[LegacyDeploymentScoreView]:
    views: list[LegacyDeploymentScoreView] = []
    for item in items:
        views.append(to_legacy_deployment_score_view(item))
    return views


def sum_legacy_deployment_score_view(view: LegacyDeploymentScoreView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_sequence = int(view.sequence)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_floor_value + float(parsed_sequence) + float(parsed_ends_at)


def legacy_deployment_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_deployment_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
