"""Regional training run entries: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalTrainingRunEntryStatus(StrEnum):
    """Where a regional training run entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalTrainingRunEntry:
    """One regional training run entry, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    locale: str
    discount: float
    owner_id: str
    rate: float
    status: RegionalTrainingRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTrainingRunEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalTrainingRunEntryStatus) -> bool:
        match self.status:
            case RegionalTrainingRunEntryStatus.REQUESTED:
                match next_:
                    case RegionalTrainingRunEntryStatus.EXPIRED:
                        return True
                return False
            case RegionalTrainingRunEntryStatus.GRANTED:
                match next_:
                    case RegionalTrainingRunEntryStatus.EXPIRED:
                        return True
                return False
            case RegionalTrainingRunEntryStatus.REVOKED:
                match next_:
                    case RegionalTrainingRunEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalTrainingRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional training run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional training run entry'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.discount - self.threshold, 2)

    def copy(self) -> RegionalTrainingRunEntry:
        return RegionalTrainingRunEntry(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            locale=self.locale,
            discount=self.discount,
            owner_id=self.owner_id,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_training_run_entry(code: str, title: str) -> RegionalTrainingRunEntry:
    """Starts a regional training run entry in status requested."""
    return RegionalTrainingRunEntry(
        code=code,
        title=title,
        threshold=0.0,
        locale="",
        discount=0.0,
        owner_id="",
        rate=0.0,
        status=RegionalTrainingRunEntryStatus.REQUESTED,
    )


class RegionalTrainingRunEntryRule(Protocol):
    """A rule a regional training run entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTrainingRunEntry) -> list[str]: ...


@dataclass
class RegionalTrainingRunEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTrainingRunEntry) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTrainingRunEntryTitleLengthRule:
    max_length: int

    def check(self, item: RegionalTrainingRunEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTrainingRunEntryOwnerIdLengthRule:
    max_length: int

    def check(self, item: RegionalTrainingRunEntry) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTrainingRunEntryRequiredOwnerIdRule:
    message: str

    def check(self, item: RegionalTrainingRunEntry) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunEntryValidator:
    """Runs every rule of a regional training run entry."""

    rules: list[RegionalTrainingRunEntryRule]

    def validate(self, item: RegionalTrainingRunEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTrainingRunEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTrainingRunEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_training_run_entry_validator() -> RegionalTrainingRunEntryValidator:
    return RegionalTrainingRunEntryValidator(
        rules=[RegionalTrainingRunEntryRateRangeRule(min=6.0, max=893.0), RegionalTrainingRunEntryTitleLengthRule(max_length=255), RegionalTrainingRunEntryOwnerIdLengthRule(max_length=120), RegionalTrainingRunEntryRequiredOwnerIdRule(message="regional training run entry needs an entry")],
    )


class RegionalTrainingRunEntryStore(Protocol):
    """Keeps regional training run entries by code."""

    def find(self, code: str) -> RegionalTrainingRunEntry | None: ...

    def save(self, item: RegionalTrainingRunEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTrainingRunEntry]: ...


@dataclass
class MemoryRegionalTrainingRunEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTrainingRunEntry]
    order: list[str]

    def find(self, code: str) -> RegionalTrainingRunEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTrainingRunEntry) -> None:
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

    def list(self) -> list[RegionalTrainingRunEntry]:
        out: list[RegionalTrainingRunEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_training_run_entry_store() -> RegionalTrainingRunEntryStore:
    return MemoryRegionalTrainingRunEntryStore(items={}, order=[])


@dataclass
class CachedRegionalTrainingRunEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTrainingRunEntryStore
    entries: dict[str, RegionalTrainingRunEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTrainingRunEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTrainingRunEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTrainingRunEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTrainingRunEntry]:
        return self.inner.list()


def new_cached_regional_training_run_entry_store(
    inner: MemoryRegionalTrainingRunEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalTrainingRunEntryStore:
    return CachedRegionalTrainingRunEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTrainingRunEntryQuery:
    """Selects regional training run entries. Empty fields match all."""

    locale: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTrainingRunEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTrainingRunEntry]) -> list[RegionalTrainingRunEntry]:
        matched: list[RegionalTrainingRunEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_training_run_entries(
    store: RegionalTrainingRunEntryStore,
    query: RegionalTrainingRunEntryQuery,
) -> list[RegionalTrainingRunEntry]:
    return query.apply(store.list())


class RegionalTrainingRunEntryStep(Protocol):
    """One step of the regional training run entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTrainingRunEntry, value: float) -> float: ...


@dataclass
class FlaggedRegionalTrainingRunEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalTrainingRunEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalTrainingRunEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalTrainingRunEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleRegionalTrainingRunEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalTrainingRunEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalTrainingRunEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalTrainingRunEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalTrainingRunEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalTrainingRunEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalTrainingRunEntryThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: RegionalTrainingRunEntry, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RegionalTrainingRunEntryEngine:
    """Runs the regional training run entry steps in order and keeps a trace of each."""

    steps: list[RegionalTrainingRunEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalTrainingRunEntry) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalTrainingRunEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_training_run_entry_engine(flags: Registry) -> RegionalTrainingRunEntryEngine:
    return RegionalTrainingRunEntryEngine(
        steps=[FlaggedRegionalTrainingRunEntryAdjuster(flags=flags, flag="regional-training-run-entry-lenient", percent=1.5), MinimumRegionalTrainingRunEntryAdjuster(minimum=46.8), LocaleRegionalTrainingRunEntryAdjuster(factors={"online": 1.22, "retail": 0.96, "central": 1.27}), PercentRegionalTrainingRunEntryAdjuster(percent=-0.9), RoundingRegionalTrainingRunEntryAdjuster(step=0.5), RegionalTrainingRunEntryThresholdOffsetAdjuster(weight=1.45)],
        trace=[],
        floor=0.4,
        ceiling=2383.2,
    )


@dataclass
class RegionalTrainingRunEntryView:
    """How screens and exports show a regional training run entry."""

    code: str
    title_text: str
    threshold: str
    locale_text: str
    discount: str
    owner_id: str
    rate: str
    status_label: str


def to_regional_training_run_entry_view(item: RegionalTrainingRunEntry) -> RegionalTrainingRunEntryView:
    return RegionalTrainingRunEntryView(
        code=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        locale_text=truncate(item.locale, 120),
        discount=format(item.discount, ".2f"),
        owner_id=item.owner_id,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_training_run_entry_views(
    items: list[RegionalTrainingRunEntry],
) -> list[RegionalTrainingRunEntryView]:
    views: list[RegionalTrainingRunEntryView] = []
    for item in items:
        views.append(to_regional_training_run_entry_view(item))
    return views


def sum_regional_training_run_entry_view(view: RegionalTrainingRunEntryView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_discount = float(view.discount)
    parsed_rate = float(view.rate)
    return parsed_threshold + parsed_discount + parsed_rate


def regional_training_run_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def regional_training_run_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_training_run_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_regional_training_run_entry(score: float) -> str:
    """Names the band a regional training run entry score falls in."""
    if score < 33.7:
        return "elevated"
    if score < 38.7:
        return "critical"
    if score < 41.2:
        return "medium"
    if score < 54.7:
        return "low"
    return "minimal"
