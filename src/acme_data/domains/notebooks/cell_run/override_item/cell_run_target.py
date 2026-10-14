"""Cell run targets: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CellRunTargetStatus(StrEnum):
    """Where a cell run target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CellRunTarget:
    """The record of a cell run target and its current status."""

    code: str
    title: str
    channel: str
    owner_id: str
    watermark: int
    timezone: str
    model_id: str
    reviewer: str
    drift: float
    name: str
    freshness_hours: int
    status: CellRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CellRunTargetStatus) -> bool:
        match self.status:
            case CellRunTargetStatus.PROPOSED:
                return next_ == CellRunTargetStatus.APPROVED or next_ == CellRunTargetStatus.REJECTED
            case CellRunTargetStatus.APPROVED:
                match next_:
                    case CellRunTargetStatus.WITHDRAWN:
                        return True
                return False
            case CellRunTargetStatus.REJECTED:
                return next_ == CellRunTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: CellRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.freshness_hours) + self.drift, 2)

    def copy(self) -> CellRunTarget:
        return CellRunTarget(
            code=self.code,
            title=self.title,
            channel=self.channel,
            owner_id=self.owner_id,
            watermark=self.watermark,
            timezone=self.timezone,
            model_id=self.model_id,
            reviewer=self.reviewer,
            drift=self.drift,
            name=self.name,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cell_run_target(code: str, title: str) -> CellRunTarget:
    """Starts a cell run target in status proposed."""
    return CellRunTarget(
        code=code,
        title=title,
        channel="",
        owner_id="",
        watermark=0,
        timezone="",
        model_id="",
        reviewer="",
        drift=0.0,
        name="",
        freshness_hours=0,
        status=CellRunTargetStatus.PROPOSED,
    )


class CellRunTargetRule(Protocol):
    """A rule a cell run target must pass. Check returns its problems, or none."""

    def check(self, item: CellRunTarget) -> list[str]: ...


@dataclass
class CellRunTargetRequiredCodeRule:
    message: str

    def check(self, item: CellRunTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunTargetCodePrefixRule:
    prefix: str

    def check(self, item: CellRunTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunTargetTitleLengthRule:
    max_length: int

    def check(self, item: CellRunTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunTargetCodeLengthRule:
    max_length: int

    def check(self, item: CellRunTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunTargetWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CellRunTarget) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class CellRunTargetAllowedChannelRule:
    allowed: list[str]

    def check(self, item: CellRunTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is above maximum"]
        return []


@dataclass
class CellRunTargetValidator:
    """Runs every rule of a cell run target."""

    rules: list[CellRunTargetRule]

    def validate(self, item: CellRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_target_validator() -> CellRunTargetValidator:
    return CellRunTargetValidator(
        rules=[CellRunTargetRequiredCodeRule(message="cell run target needs a value"), CellRunTargetCodePrefixRule(prefix="X"), CellRunTargetTitleLengthRule(max_length=255), CellRunTargetCodeLengthRule(max_length=1000), CellRunTargetWatermarkRangeRule(min=1000, max=3600), CellRunTargetAllowedChannelRule(allowed=[])],
    )


class CellRunTargetStore(Protocol):
    """Keeps cell run targets by code."""

    def find(self, code: str) -> CellRunTarget | None: ...

    def save(self, item: CellRunTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunTarget]: ...


@dataclass
class MemoryCellRunTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunTarget]
    order: list[str]

    def find(self, code: str) -> CellRunTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunTarget) -> None:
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

    def list(self) -> list[CellRunTarget]:
        out: list[CellRunTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_target_store() -> CellRunTargetStore:
    return MemoryCellRunTargetStore(items={}, order=[])


@dataclass
class CachedCellRunTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunTargetStore
    entries: dict[str, CellRunTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunTarget]:
        return self.inner.list()


def new_cached_cell_run_target_store(inner: MemoryCellRunTargetStore, ttl: int, clock: Clock) -> CellRunTargetStore:
    return CachedCellRunTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunTargetQuery:
    """Selects cell run targets. Empty fields match all."""

    channel: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunTarget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunTarget]) -> list[CellRunTarget]:
        matched: list[CellRunTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_targets(store: CellRunTargetStore, query: CellRunTargetQuery) -> list[CellRunTarget]:
    return query.apply(store.list())


class CellRunTargetStep(Protocol):
    """One step of the cell run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunTarget, value: float) -> float: ...


@dataclass
class RoundingCellRunTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCellRunTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCellRunTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CellRunTargetDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: CellRunTarget, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CellRunTargetEngine:
    """Runs the cell run target steps in order and keeps a trace of each."""

    steps: list[CellRunTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CellRunTarget) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[CellRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cell_run_target_engine() -> CellRunTargetEngine:
    return CellRunTargetEngine(
        steps=[RoundingCellRunTargetAdjuster(step=0.05), TieredCellRunTargetAdjuster(bounds=[1754.0, 3554.0, 4564.0, 5865.0], rates=[1.13, 1.01, 0.88, 0.91]), PercentCellRunTargetAdjuster(percent=22.3), CellRunTargetDriftOffsetAdjuster(weight=0.14)],
        trace=[],
        floor=4.6,
        ceiling=15882.7,
    )


@dataclass
class CellRunTargetView:
    """How screens and exports show a cell run target."""

    code: str
    title: str
    channel: str
    owner_id: str
    watermark: str
    timezone: str
    model_id_text: str
    reviewer_text: str
    drift_text: str
    name_text: str
    freshness_hours_text: str
    status_label: str


def to_cell_run_target_view(item: CellRunTarget) -> CellRunTargetView:
    return CellRunTargetView(
        code=item.code,
        title=item.title,
        channel=item.channel,
        owner_id=item.owner_id,
        watermark=str(item.watermark),
        timezone=item.timezone,
        model_id_text=truncate(item.model_id, 120),
        reviewer_text=item.reviewer,
        drift_text=format(item.drift, ".2f"),
        name_text=item.name,
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_target_views(items: list[CellRunTarget]) -> list[CellRunTargetView]:
    views: list[CellRunTargetView] = []
    for item in items:
        views.append(to_cell_run_target_view(item))
    return views


def sum_cell_run_target_view(view: CellRunTargetView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_drift = float(view.drift_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_watermark) + parsed_drift + float(parsed_freshness_hours)


def normalize_cell_run_target_code(code: str) -> str:
    """Puts a cell run target code in its canonical CRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRT-"):
        return clean
    return f"CRT-{clean.replace(' ', '-')}"


def cell_run_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2224.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2224.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_cell_run_target(score: float) -> str:
    """Names the band a cell run target score falls in."""
    if score < 17.5:
        return "medium"
    if score < 31.8:
        return "elevated"
    if score < 69.0:
        return "critical"
    if score < 73.5:
        return "low"
    return "minimal"


def cell_run_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
