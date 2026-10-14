"""Capped quarantine thresholds: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_score.capped_rule_set_score import normalize_capped_rule_set_score_code
from acme_data.domains.quality.rule_set.set_score.weighted_rule_set_bundle import WeightedRuleSetBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CappedQuarantineThresholdStatus(StrEnum):
    """Where a capped quarantine threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedQuarantineThreshold:
    """A capped quarantine threshold as the quarantine team keeps it."""

    code: str
    title: str
    description: str
    margin: float
    duration_minutes: int
    notes: str
    maximum: float
    null_ratio: float
    name: str
    status: CappedQuarantineThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQuarantineThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedQuarantineThresholdStatus) -> bool:
        match self.status:
            case CappedQuarantineThresholdStatus.REQUESTED:
                match next_:
                    case CappedQuarantineThresholdStatus.REVOKED | CappedQuarantineThresholdStatus.EXPIRED:
                        return True
                return False
            case CappedQuarantineThresholdStatus.GRANTED:
                match next_:
                    case CappedQuarantineThresholdStatus.REVOKED | CappedQuarantineThresholdStatus.EXPIRED:
                        return True
                return False
            case CappedQuarantineThresholdStatus.REVOKED:
                match next_:
                    case CappedQuarantineThresholdStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedQuarantineThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped quarantine threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.duration_minutes) + self.maximum, 2)

    def copy(self) -> CappedQuarantineThreshold:
        return CappedQuarantineThreshold(
            code=self.code,
            title=self.title,
            description=self.description,
            margin=self.margin,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            maximum=self.maximum,
            null_ratio=self.null_ratio,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_quarantine_threshold(code: str, title: str) -> CappedQuarantineThreshold:
    """Starts a capped quarantine threshold in status requested."""
    return CappedQuarantineThreshold(
        code=code,
        title=title,
        description="",
        margin=0.0,
        duration_minutes=0,
        notes="",
        maximum=0.0,
        null_ratio=0.0,
        name="",
        status=CappedQuarantineThresholdStatus.REQUESTED,
    )


class CappedQuarantineThresholdRule(Protocol):
    """A rule a capped quarantine threshold must pass. Check returns its problems, or none."""

    def check(self, item: CappedQuarantineThreshold) -> list[str]: ...


@dataclass
class CappedQuarantineThresholdRequiredDescriptionRule:
    message: str

    def check(self, item: CappedQuarantineThreshold) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQuarantineThresholdRequiredTitleRule:
    message: str

    def check(self, item: CappedQuarantineThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQuarantineThresholdCodeLengthRule:
    max_length: int

    def check(self, item: CappedQuarantineThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQuarantineThresholdRequiredCodeRule:
    message: str

    def check(self, item: CappedQuarantineThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQuarantineThresholdNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedQuarantineThreshold) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class CappedQuarantineThresholdValidator:
    """Runs every rule of a capped quarantine threshold."""

    rules: list[CappedQuarantineThresholdRule]

    def validate(self, item: CappedQuarantineThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedQuarantineThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQuarantineThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_quarantine_threshold_validator() -> CappedQuarantineThresholdValidator:
    return CappedQuarantineThresholdValidator(
        rules=[CappedQuarantineThresholdRequiredDescriptionRule(message="capped quarantine threshold needs this field"), CappedQuarantineThresholdRequiredTitleRule(message="capped quarantine threshold needs an entry"), CappedQuarantineThresholdCodeLengthRule(max_length=120), CappedQuarantineThresholdRequiredCodeRule(message="capped quarantine threshold needs a value"), CappedQuarantineThresholdNullRatioRangeRule(min=8.7, max=3028.7)],
    )


class CappedQuarantineThresholdStore(Protocol):
    """Keeps capped quarantine thresholds by code."""

    def find(self, code: str) -> CappedQuarantineThreshold | None: ...

    def save(self, item: CappedQuarantineThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedQuarantineThreshold]: ...


@dataclass
class MemoryCappedQuarantineThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedQuarantineThreshold]
    order: list[str]

    def find(self, code: str) -> CappedQuarantineThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedQuarantineThreshold) -> None:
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

    def list(self) -> list[CappedQuarantineThreshold]:
        out: list[CappedQuarantineThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_quarantine_threshold_store() -> CappedQuarantineThresholdStore:
    return MemoryCappedQuarantineThresholdStore(items={}, order=[])


@dataclass
class CachedCappedQuarantineThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedQuarantineThresholdStore
    entries: dict[str, CappedQuarantineThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedQuarantineThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedQuarantineThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedQuarantineThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedQuarantineThreshold]:
        return self.inner.list()


def new_cached_capped_quarantine_threshold_store(
    inner: MemoryCappedQuarantineThresholdStore,
    ttl: int,
    clock: Clock,
) -> CappedQuarantineThresholdStore:
    return CachedCappedQuarantineThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedQuarantineThresholdQuery:
    """Selects capped quarantine thresholds. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedQuarantineThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedQuarantineThreshold]) -> list[CappedQuarantineThreshold]:
        matched: list[CappedQuarantineThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_quarantine_thresholds(
    store: CappedQuarantineThresholdStore,
    query: CappedQuarantineThresholdQuery,
) -> list[CappedQuarantineThreshold]:
    return query.apply(store.list())


class CappedQuarantineThresholdFactor(Protocol):
    """One step of the capped quarantine threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQuarantineThreshold, value: float) -> float: ...


@dataclass
class RoundingCappedQuarantineThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedQuarantineThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedQuarantineThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedQuarantineThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCappedQuarantineThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedQuarantineThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCappedQuarantineThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedQuarantineThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedQuarantineThresholdEngine:
    """Runs the capped quarantine threshold steps in order and keeps a trace of each."""

    steps: list[CappedQuarantineThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedQuarantineThreshold) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedQuarantineThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_quarantine_threshold_engine() -> CappedQuarantineThresholdEngine:
    return CappedQuarantineThresholdEngine(
        steps=[RoundingCappedQuarantineThresholdAdjuster(step=0.1), TieredCappedQuarantineThresholdAdjuster(bounds=[1023.0, 2952.0], rates=[1.1, 0.99]), CapCappedQuarantineThresholdAdjuster(cap=30706.0), MinimumCappedQuarantineThresholdAdjuster(minimum=19.0)],
        trace=[],
        floor=1.8,
        ceiling=57195.4,
    )


@dataclass
class CappedQuarantineThresholdView:
    """How screens and exports show a capped quarantine threshold."""

    code: str
    title: str
    description: str
    margin: str
    duration_minutes_text: str
    notes_text: str
    maximum_text: str
    null_ratio: str
    name: str
    status_label: str


def to_capped_quarantine_threshold_view(item: CappedQuarantineThreshold) -> CappedQuarantineThresholdView:
    return CappedQuarantineThresholdView(
        code=item.code,
        title=item.title,
        description=item.description,
        margin=format(item.margin, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        notes_text=truncate(item.notes, 80),
        maximum_text=format(item.maximum, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        name=truncate(item.name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_capped_quarantine_threshold_views(
    items: list[CappedQuarantineThreshold],
) -> list[CappedQuarantineThresholdView]:
    views: list[CappedQuarantineThresholdView] = []
    for item in items:
        views.append(to_capped_quarantine_threshold_view(item))
    return views


def sum_capped_quarantine_threshold_view(view: CappedQuarantineThresholdView) -> float:
    parsed_margin = float(view.margin)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_maximum = float(view.maximum_text)
    return parsed_margin + float(parsed_duration_minutes) + parsed_maximum


def normalize_capped_quarantine_threshold_code(code: str) -> str:
    """Puts a capped quarantine threshold code in its canonical CQT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CQT-"):
        return clean
    return f"CQT-{clean.replace(' ', '-')}"


def capped_quarantine_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_quarantine_threshold(score: float) -> str:
    """Names the band a capped quarantine threshold score falls in."""
    if score < 44.3:
        return "ok"
    if score < 52.5:
        return "high"
    if score < 88.0:
        return "low"
    return "elevated"


def capped_quarantine_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_weighted_rule_set_bundles_for_threshold(items: list[WeightedRuleSetBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_capped_quarantine_thresholds_from_bundle(
    items: list[WeightedRuleSetBundle],
) -> list[CappedQuarantineThreshold]:
    out: list[CappedQuarantineThreshold] = []
    for item in items:
        derived = new_capped_quarantine_threshold(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_capped_quarantine_threshold(item: CappedQuarantineThreshold) -> str:
    return normalize_capped_rule_set_score_code(item.code)
