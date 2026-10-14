"""Manual mapping windows: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualMappingWindowStatus(StrEnum):
    """Where a manual mapping window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualMappingWindow:
    """One manual mapping window, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    margin: float
    sample_rate: float
    dataset_id: str
    region: str
    country: str
    batch_size: int
    amount: float
    status: ManualMappingWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMappingWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualMappingWindowStatus) -> bool:
        match self.status:
            case ManualMappingWindowStatus.PLANNED:
                return next_ == ManualMappingWindowStatus.SCHEDULED or next_ == ManualMappingWindowStatus.CANCELLED
            case ManualMappingWindowStatus.SCHEDULED:
                match next_:
                    case ManualMappingWindowStatus.COMPLETED:
                        return True
                return False
            case ManualMappingWindowStatus.IN_PROGRESS:
                return next_ == ManualMappingWindowStatus.CANCELLED
            case ManualMappingWindowStatus.COMPLETED:
                return next_ == ManualMappingWindowStatus.CANCELLED
        return False

    def move_to(self, next_: ManualMappingWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual mapping window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(self.amount * float(self.batch_size), 2)

    def copy(self) -> ManualMappingWindow:
        return ManualMappingWindow(
            code=self.code,
            title=self.title,
            label=self.label,
            margin=self.margin,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            region=self.region,
            country=self.country,
            batch_size=self.batch_size,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_mapping_window(code: str, title: str) -> ManualMappingWindow:
    """Starts a manual mapping window in status planned."""
    return ManualMappingWindow(
        code=code,
        title=title,
        label="",
        margin=0.0,
        sample_rate=0.0,
        dataset_id="",
        region="",
        country="",
        batch_size=0,
        amount=0.0,
        status=ManualMappingWindowStatus.PLANNED,
    )


class ManualMappingWindowRule(Protocol):
    """A rule a manual mapping window must pass. Check returns its problems, or none."""

    def check(self, item: ManualMappingWindow) -> list[str]: ...


@dataclass
class ManualMappingWindowRequiredTitleRule:
    message: str

    def check(self, item: ManualMappingWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMappingWindowBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualMappingWindow) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ManualMappingWindowTitleLengthRule:
    max_length: int

    def check(self, item: ManualMappingWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMappingWindowValidator:
    """Runs every rule of a manual mapping window."""

    rules: list[ManualMappingWindowRule]

    def validate(self, item: ManualMappingWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualMappingWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMappingWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_mapping_window_validator() -> ManualMappingWindowValidator:
    return ManualMappingWindowValidator(
        rules=[ManualMappingWindowRequiredTitleRule(message="manual mapping window needs a value"), ManualMappingWindowBatchSizeRangeRule(min=32, max=3600), ManualMappingWindowTitleLengthRule(max_length=86400)],
    )


class ManualMappingWindowStore(Protocol):
    """Keeps manual mapping windows by code."""

    def find(self, code: str) -> ManualMappingWindow | None: ...

    def save(self, item: ManualMappingWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMappingWindow]: ...


@dataclass
class MemoryManualMappingWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMappingWindow]
    order: list[str]

    def find(self, code: str) -> ManualMappingWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMappingWindow) -> None:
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

    def list(self) -> list[ManualMappingWindow]:
        out: list[ManualMappingWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_mapping_window_store() -> ManualMappingWindowStore:
    return MemoryManualMappingWindowStore(items={}, order=[])


@dataclass
class CachedManualMappingWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMappingWindowStore
    entries: dict[str, ManualMappingWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMappingWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMappingWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMappingWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMappingWindow]:
        return self.inner.list()


def new_cached_manual_mapping_window_store(
    inner: MemoryManualMappingWindowStore,
    ttl: int,
    clock: Clock,
) -> ManualMappingWindowStore:
    return CachedManualMappingWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMappingWindowQuery:
    """Selects manual mapping windows. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMappingWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMappingWindow]) -> list[ManualMappingWindow]:
        matched: list[ManualMappingWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_mapping_windows(
    store: ManualMappingWindowStore,
    query: ManualMappingWindowQuery,
) -> list[ManualMappingWindow]:
    return query.apply(store.list())


class ManualMappingWindowAdjuster(Protocol):
    """One step of the manual mapping window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualMappingWindow, value: float) -> float: ...


@dataclass
class PercentManualMappingWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualMappingWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualMappingWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualMappingWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualMappingWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualMappingWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualMappingWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualMappingWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualMappingWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualMappingWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionManualMappingWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ManualMappingWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualMappingWindowEngine:
    """Runs the manual mapping window steps in order and keeps a trace of each."""

    steps: list[ManualMappingWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualMappingWindow) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ManualMappingWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_mapping_window_engine(flags: Registry) -> ManualMappingWindowEngine:
    return ManualMappingWindowEngine(
        steps=[PercentManualMappingWindowAdjuster(percent=-12.6), CapManualMappingWindowAdjuster(cap=10786.0), FlaggedManualMappingWindowAdjuster(flags=flags, flag="manual-mapping-window-strict", percent=0.9), MinimumManualMappingWindowAdjuster(minimum=33.6), RoundingManualMappingWindowAdjuster(step=5.0), RegionManualMappingWindowAdjuster(factors={"online": 0.78, "retail": 1.12})],
        trace=[],
        floor=3.5,
        ceiling=30311.7,
    )


@dataclass
class ManualMappingWindowView:
    """How screens and exports show a manual mapping window."""

    code: str
    title_text: str
    label_text: str
    margin: str
    sample_rate_text: str
    dataset_id: str
    region: str
    country: str
    batch_size: str
    amount: str
    status_label: str


def to_manual_mapping_window_view(item: ManualMappingWindow) -> ManualMappingWindowView:
    return ManualMappingWindowView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 120),
        label_text=item.label,
        margin=format(item.margin, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        dataset_id=item.dataset_id,
        region=truncate(item.region, 64),
        country=item.country,
        batch_size=str(item.batch_size),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_mapping_window_views(items: list[ManualMappingWindow]) -> list[ManualMappingWindowView]:
    views: list[ManualMappingWindowView] = []
    for item in items:
        views.append(to_manual_mapping_window_view(item))
    return views


def sum_manual_mapping_window_view(view: ManualMappingWindowView) -> float:
    parsed_margin = float(view.margin)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_batch_size = int(view.batch_size)
    return parsed_margin + parsed_sample_rate + float(parsed_batch_size)


def manual_mapping_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81285.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81285.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_mapping_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_mapping_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
