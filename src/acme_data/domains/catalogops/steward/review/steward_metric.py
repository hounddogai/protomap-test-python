"""Steward metrics: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StewardMetricStatus(StrEnum):
    """Where a steward metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardMetric:
    """A steward metric as the steward team keeps it."""

    code: str
    title: str
    reviewer: str
    row_count: int
    attributes: dict[str, str]
    watermark: int
    status: StewardMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardMetricStatus) -> bool:
        match self.status:
            case StewardMetricStatus.CREATED:
                match next_:
                    case StewardMetricStatus.VALIDATED | StewardMetricStatus.RETIRED:
                        return True
                return False
            case StewardMetricStatus.VALIDATED:
                return next_ == StewardMetricStatus.PUBLISHED or next_ == StewardMetricStatus.RETIRED
            case StewardMetricStatus.PUBLISHED:
                return next_ == StewardMetricStatus.RETIRED
        return False

    def move_to(self, next_: StewardMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'steward metric'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) + float(self.row_count), 2)

    def copy(self) -> StewardMetric:
        return StewardMetric(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            row_count=self.row_count,
            attributes=self.attributes,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_steward_metric(code: str, title: str) -> StewardMetric:
    """Starts a steward metric in status created."""
    return StewardMetric(
        code=code,
        title=title,
        reviewer="",
        row_count=0,
        attributes={},
        watermark=0,
        status=StewardMetricStatus.CREATED,
    )


class StewardMetricRule(Protocol):
    """A rule a steward metric must pass. Check returns its problems, or none."""

    def check(self, item: StewardMetric) -> list[str]: ...


@dataclass
class StewardMetricCodePrefixRule:
    prefix: str

    def check(self, item: StewardMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardMetricTitleLengthRule:
    max_length: int

    def check(self, item: StewardMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardMetricReviewerLengthRule:
    max_length: int

    def check(self, item: StewardMetric) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardMetricRowCountRangeRule:
    min: int
    max: int

    def check(self, item: StewardMetric) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class StewardMetricCodeLengthRule:
    max_length: int

    def check(self, item: StewardMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardMetricValidator:
    """Runs every rule of a steward metric."""

    rules: list[StewardMetricRule]

    def validate(self, item: StewardMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_metric_validator() -> StewardMetricValidator:
    return StewardMetricValidator(
        rules=[StewardMetricCodePrefixRule(prefix="REF"), StewardMetricTitleLengthRule(max_length=1000), StewardMetricReviewerLengthRule(max_length=3600), StewardMetricRowCountRangeRule(min=32, max=255), StewardMetricCodeLengthRule(max_length=120)],
    )


class StewardMetricStore(Protocol):
    """Keeps steward metrics by code."""

    def find(self, code: str) -> StewardMetric | None: ...

    def save(self, item: StewardMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardMetric]: ...


@dataclass
class MemoryStewardMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardMetric]
    order: list[str]

    def find(self, code: str) -> StewardMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardMetric) -> None:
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

    def list(self) -> list[StewardMetric]:
        out: list[StewardMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_metric_store() -> StewardMetricStore:
    return MemoryStewardMetricStore(items={}, order=[])


@dataclass
class CachedStewardMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardMetricStore
    entries: dict[str, StewardMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardMetric]:
        return self.inner.list()


def new_cached_steward_metric_store(inner: MemoryStewardMetricStore, ttl: int, clock: Clock) -> StewardMetricStore:
    return CachedStewardMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardMetricQuery:
    """Selects steward metrics. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardMetric]) -> list[StewardMetric]:
        matched: list[StewardMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_metrics(store: StewardMetricStore, query: StewardMetricQuery) -> list[StewardMetric]:
    return query.apply(store.list())


class StewardMetricFactor(Protocol):
    """One step of the steward metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardMetric, value: float) -> float: ...


@dataclass
class RoundingStewardMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStewardMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStewardMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStewardMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleStewardMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StewardMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStewardMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StewardMetricEngine:
    """Runs the steward metric steps in order and keeps a trace of each."""

    steps: list[StewardMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StewardMetric) -> float:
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

    def evaluate_all(self, items: list[StewardMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_steward_metric_engine(flags: Registry) -> StewardMetricEngine:
    return StewardMetricEngine(
        steps=[RoundingStewardMetricAdjuster(step=5.0), TieredStewardMetricAdjuster(bounds=[2278.0, 2301.0], rates=[1.01, 0.82]), MinimumStewardMetricAdjuster(minimum=39.5), FlaggedStewardMetricAdjuster(flags=flags, flag="steward-metric-default", percent=2.5), TitleStewardMetricAdjuster(factors={"north": 0.99, "online": 0.97, "retail": 1.11}), CapStewardMetricAdjuster(cap=1715.0)],
        trace=[],
        floor=1.6,
        ceiling=78701.7,
    )


@dataclass
class StewardMetricView:
    """How screens and exports show a steward metric."""

    code: str
    title_text: str
    reviewer: str
    row_count_text: str
    watermark: str
    status_label: str


def to_steward_metric_view(item: StewardMetric) -> StewardMetricView:
    return StewardMetricView(
        code=truncate(item.code, 120),
        title_text=item.title,
        reviewer=item.reviewer,
        row_count_text=str(item.row_count),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_steward_metric_views(items: list[StewardMetric]) -> list[StewardMetricView]:
    views: list[StewardMetricView] = []
    for item in items:
        views.append(to_steward_metric_view(item))
    return views


def sum_steward_metric_view(view: StewardMetricView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_row_count) + float(parsed_watermark)


@dataclass
class StewardMetricService:
    """Moves steward metrics through their life cycle and keeps a journal of what it did."""

    store: StewardMetricStore
    validator: StewardMetricValidator
    clock: Clock
    journal: list[str]
    engine: StewardMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardMetricStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardMetricStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward metric {code} not found")
        result = self.engine.compute(item)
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


def new_steward_metric_service(store: StewardMetricStore, clock: Clock, flags: Registry) -> StewardMetricService:
    return StewardMetricService(
        store=store,
        validator=default_steward_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_metric_engine(flags),
    )


def steward_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19138.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19138.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_steward_metric_code(code: str) -> str:
    """Puts a steward metric code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"


def steward_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
