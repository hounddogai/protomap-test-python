"""Pending classification scores: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PendingClassificationScoreStatus(StrEnum):
    """Where a pending classification score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingClassificationScore:
    """The record of a pending classification score and its current status."""

    code: str
    label: str
    maximum: float
    drift: float
    watermark: int
    status: PendingClassificationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingClassificationScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingClassificationScoreStatus) -> bool:
        match self.status:
            case PendingClassificationScoreStatus.PLANNED:
                return next_ == PendingClassificationScoreStatus.IN_PROGRESS or next_ == PendingClassificationScoreStatus.CANCELLED
            case PendingClassificationScoreStatus.SCHEDULED:
                return next_ == PendingClassificationScoreStatus.CANCELLED
            case PendingClassificationScoreStatus.IN_PROGRESS:
                return next_ == PendingClassificationScoreStatus.CANCELLED
            case PendingClassificationScoreStatus.COMPLETED:
                match next_:
                    case PendingClassificationScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingClassificationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending classification score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_load(self) -> float:
        return round(float(self.watermark) + self.drift, 2)

    def copy(self) -> PendingClassificationScore:
        return PendingClassificationScore(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            drift=self.drift,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_classification_score(code: str, label: str) -> PendingClassificationScore:
    """Starts a pending classification score in status planned."""
    return PendingClassificationScore(
        code=code,
        label=label,
        maximum=0.0,
        drift=0.0,
        watermark=0,
        status=PendingClassificationScoreStatus.PLANNED,
    )


class PendingClassificationScoreRule(Protocol):
    """A rule a pending classification score must pass. Check returns its problems, or none."""

    def check(self, item: PendingClassificationScore) -> list[str]: ...


@dataclass
class PendingClassificationScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: PendingClassificationScore) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingClassificationScoreRequiredLabelRule:
    message: str

    def check(self, item: PendingClassificationScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingClassificationScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingClassificationScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class PendingClassificationScoreValidator:
    """Runs every rule of a pending classification score."""

    rules: list[PendingClassificationScoreRule]

    def validate(self, item: PendingClassificationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingClassificationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingClassificationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_classification_score_validator() -> PendingClassificationScoreValidator:
    return PendingClassificationScoreValidator(
        rules=[PendingClassificationScoreDriftRangeRule(min=6.1, max=3278.4), PendingClassificationScoreRequiredLabelRule(message="pending classification score needs this field"), PendingClassificationScoreAllowedCodeRule(allowed=["adaptive", "weighted", "primary"])],
    )


class PendingClassificationScoreStore(Protocol):
    """Keeps pending classification scores by code."""

    def find(self, code: str) -> PendingClassificationScore | None: ...

    def save(self, item: PendingClassificationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingClassificationScore]: ...


@dataclass
class MemoryPendingClassificationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingClassificationScore]
    order: list[str]

    def find(self, code: str) -> PendingClassificationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingClassificationScore) -> None:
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

    def list(self) -> list[PendingClassificationScore]:
        out: list[PendingClassificationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_classification_score_store() -> PendingClassificationScoreStore:
    return MemoryPendingClassificationScoreStore(items={}, order=[])


@dataclass
class CachedPendingClassificationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingClassificationScoreStore
    entries: dict[str, PendingClassificationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingClassificationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingClassificationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingClassificationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingClassificationScore]:
        return self.inner.list()


def new_cached_pending_classification_score_store(
    inner: MemoryPendingClassificationScoreStore,
    ttl: int,
    clock: Clock,
) -> PendingClassificationScoreStore:
    return CachedPendingClassificationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingClassificationScoreQuery:
    """Selects pending classification scores. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingClassificationScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingClassificationScore]) -> list[PendingClassificationScore]:
        matched: list[PendingClassificationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_classification_scores(
    store: PendingClassificationScoreStore,
    query: PendingClassificationScoreQuery,
) -> list[PendingClassificationScore]:
    return query.apply(store.list())


class PendingClassificationScoreAdjuster(Protocol):
    """One step of the pending classification score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingClassificationScore, value: float) -> float: ...


@dataclass
class MinimumPendingClassificationScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingClassificationScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPendingClassificationScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingClassificationScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingClassificationScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingClassificationScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelPendingClassificationScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingClassificationScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingClassificationScoreEngine:
    """Runs the pending classification score steps in order and keeps a trace of each."""

    steps: list[PendingClassificationScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingClassificationScore) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[PendingClassificationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_classification_score_engine(flags: Registry) -> PendingClassificationScoreEngine:
    return PendingClassificationScoreEngine(
        steps=[MinimumPendingClassificationScoreAdjuster(minimum=40.1), FlaggedPendingClassificationScoreAdjuster(flags=flags, flag="pending-classification-score-manual", percent=0.5), TieredPendingClassificationScoreAdjuster(bounds=[1738.0, 2404.0, 3273.0], rates=[1.07, 0.85, 1.02]), LabelPendingClassificationScoreAdjuster(factors={"online": 1.21, "central": 0.72, "north": 1.01})],
        trace=[],
        floor=0.3,
        ceiling=40932.2,
    )


@dataclass
class PendingClassificationScoreView:
    """How screens and exports show a pending classification score."""

    code: str
    label_text: str
    maximum: str
    drift: str
    watermark: str
    status_label: str


def to_pending_classification_score_view(item: PendingClassificationScore) -> PendingClassificationScoreView:
    return PendingClassificationScoreView(
        code=truncate(item.code, 64),
        label_text=item.label,
        maximum=format(item.maximum, ".2f"),
        drift=format(item.drift, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_pending_classification_score_views(
    items: list[PendingClassificationScore],
) -> list[PendingClassificationScoreView]:
    views: list[PendingClassificationScoreView] = []
    for item in items:
        views.append(to_pending_classification_score_view(item))
    return views


def sum_pending_classification_score_view(view: PendingClassificationScoreView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_drift = float(view.drift)
    parsed_watermark = int(view.watermark)
    return parsed_maximum + parsed_drift + float(parsed_watermark)


@dataclass
class PendingClassificationScoreManager:
    """Moves pending classification scores through their life cycle and keeps a journal of what it did."""

    store: PendingClassificationScoreStore
    validator: PendingClassificationScoreValidator
    clock: Clock
    journal: list[str]
    engine: PendingClassificationScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingClassificationScoreStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingClassificationScoreStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification score {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_pending_classification_score_manager(
    store: PendingClassificationScoreStore,
    clock: Clock,
    flags: Registry,
) -> PendingClassificationScoreManager:
    return PendingClassificationScoreManager(
        store=store,
        validator=default_pending_classification_score_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_classification_score_engine(flags),
    )


def normalize_pending_classification_score_code(code: str) -> str:
    """Puts a pending classification score code in its canonical PCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCS-"):
        return clean
    return f"PCS-{clean.replace(' ', '-')}"


def pending_classification_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def pending_classification_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
