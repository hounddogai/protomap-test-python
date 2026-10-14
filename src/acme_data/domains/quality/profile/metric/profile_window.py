"""Profile windows: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.metric.expectation_group import ExpectationGroup
from acme_data.domains.quality.expectation.metric.expectation_metric import expectation_metric_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ProfileWindowStatus(StrEnum):
    """Where a profile window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ProfileWindow:
    """One profile window, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    window_days: int
    maximum: float
    score: float
    bytes_scanned: int
    cost: float
    retries: int
    quantity: int
    ceiling: float
    status: ProfileWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ProfileWindowStatus) -> bool:
        match self.status:
            case ProfileWindowStatus.CREATED:
                return next_ == ProfileWindowStatus.VALIDATED or next_ == ProfileWindowStatus.PUBLISHED
            case ProfileWindowStatus.VALIDATED:
                match next_:
                    case ProfileWindowStatus.PUBLISHED:
                        return True
                return False
            case ProfileWindowStatus.PUBLISHED:
                match next_:
                    case ProfileWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.quantity) + float(self.retries), 2)

    def copy(self) -> ProfileWindow:
        return ProfileWindow(
            code=self.code,
            title=self.title,
            drift=self.drift,
            window_days=self.window_days,
            maximum=self.maximum,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            cost=self.cost,
            retries=self.retries,
            quantity=self.quantity,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_profile_window(code: str, title: str) -> ProfileWindow:
    """Starts a profile window in status created."""
    return ProfileWindow(
        code=code,
        title=title,
        drift=0.0,
        window_days=0,
        maximum=0.0,
        score=0.0,
        bytes_scanned=0,
        cost=0.0,
        retries=0,
        quantity=0,
        ceiling=0.0,
        status=ProfileWindowStatus.CREATED,
    )


class ProfileWindowRule(Protocol):
    """A rule a profile window must pass. Check returns its problems, or none."""

    def check(self, item: ProfileWindow) -> list[str]: ...


@dataclass
class ProfileWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ProfileWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ProfileWindowTitleLengthRule:
    max_length: int

    def check(self, item: ProfileWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileWindowMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ProfileWindow) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ProfileWindowRequiredCodeRule:
    message: str

    def check(self, item: ProfileWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileWindowCodeLengthRule:
    max_length: int

    def check(self, item: ProfileWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileWindowValidator:
    """Runs every rule of a profile window."""

    rules: list[ProfileWindowRule]

    def validate(self, item: ProfileWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_window_validator() -> ProfileWindowValidator:
    return ProfileWindowValidator(
        rules=[ProfileWindowAllowedCodeRule(allowed=[]), ProfileWindowTitleLengthRule(max_length=32), ProfileWindowMaximumRangeRule(min=3.4, max=273.4), ProfileWindowRequiredCodeRule(message="profile window needs an entry"), ProfileWindowCodeLengthRule(max_length=3600)],
    )


class ProfileWindowStore(Protocol):
    """Keeps profile windows by code."""

    def find(self, code: str) -> ProfileWindow | None: ...

    def save(self, item: ProfileWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileWindow]: ...


@dataclass
class MemoryProfileWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileWindow]
    order: list[str]

    def find(self, code: str) -> ProfileWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileWindow) -> None:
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

    def list(self) -> list[ProfileWindow]:
        out: list[ProfileWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_window_store() -> ProfileWindowStore:
    return MemoryProfileWindowStore(items={}, order=[])


@dataclass
class CachedProfileWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileWindowStore
    entries: dict[str, ProfileWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileWindow]:
        return self.inner.list()


def new_cached_profile_window_store(inner: MemoryProfileWindowStore, ttl: int, clock: Clock) -> ProfileWindowStore:
    return CachedProfileWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileWindowQuery:
    """Selects profile windows. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileWindow]) -> list[ProfileWindow]:
        matched: list[ProfileWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_windows(store: ProfileWindowStore, query: ProfileWindowQuery) -> list[ProfileWindow]:
    return query.apply(store.list())


class ProfileWindowStep(Protocol):
    """One step of the profile window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileWindow, value: float) -> float: ...


@dataclass
class CapProfileWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingProfileWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredProfileWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ProfileWindowEngine:
    """Runs the profile window steps in order and keeps a trace of each."""

    steps: list[ProfileWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ProfileWindow) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_profile_window_engine() -> ProfileWindowEngine:
    return ProfileWindowEngine(
        steps=[CapProfileWindowAdjuster(cap=1898.0), RoundingProfileWindowAdjuster(step=0.5), TieredProfileWindowAdjuster(bounds=[3417.0, 4298.0, 5890.0, 9460.0], rates=[1.18, 1.06, 1.02, 1.14])],
        trace=[],
        floor=4.6,
        ceiling=5001.5,
    )


@dataclass
class ProfileWindowView:
    """How screens and exports show a profile window."""

    code_text: str
    title: str
    drift: str
    window_days: str
    maximum: str
    score: str
    bytes_scanned_text: str
    cost_text: str
    retries: str
    quantity_text: str
    ceiling: str
    status_label: str


def to_profile_window_view(item: ProfileWindow) -> ProfileWindowView:
    return ProfileWindowView(
        code_text=truncate(item.code, 64),
        title=truncate(item.title, 120),
        drift=format(item.drift, ".2f"),
        window_days=str(item.window_days),
        maximum=format(item.maximum, ".2f"),
        score=format(item.score, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        cost_text=format(item.cost, ".2f"),
        retries=str(item.retries),
        quantity_text=str(item.quantity),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_window_views(items: list[ProfileWindow]) -> list[ProfileWindowView]:
    views: list[ProfileWindowView] = []
    for item in items:
        views.append(to_profile_window_view(item))
    return views


def sum_profile_window_view(view: ProfileWindowView) -> float:
    parsed_drift = float(view.drift)
    parsed_window_days = int(view.window_days)
    parsed_maximum = float(view.maximum)
    return parsed_drift + float(parsed_window_days) + parsed_maximum


def profile_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_profile_window(score: float) -> str:
    """Names the band a profile window score falls in."""
    if score < 6.0:
        return "critical"
    if score < 40.7:
        return "minimal"
    if score < 90.4:
        return "ok"
    if score < 95.5:
        return "medium"
    return "high"


def probe_profile_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_expectation_groups_for_window(items: list[ExpectationGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_profile_windows_from_group(items: list[ExpectationGroup]) -> list[ProfileWindow]:
    out: list[ProfileWindow] = []
    for item in items:
        derived = new_profile_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_profile_window(item: ProfileWindow) -> str:
    return expectation_metric_bucket(item.weighted_value())
