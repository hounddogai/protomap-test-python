"""Scheduled profile windows: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.variance.incident_forecast import IncidentForecast
from acme_data.domains.quality.incident.variance.incident_variance import incident_variance_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledProfileWindowStatus(StrEnum):
    """Where a scheduled profile window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledProfileWindow:
    """A scheduled profile window as the profile team keeps it."""

    code: str
    name: str
    owner_team: str
    score: float
    amount: float
    maximum: float
    ratio: float
    rate: float
    currency: str
    source: str
    dataset_id: str
    status: ScheduledProfileWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledProfileWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledProfileWindowStatus) -> bool:
        match self.status:
            case ScheduledProfileWindowStatus.OPEN:
                match next_:
                    case ScheduledProfileWindowStatus.IN_REVIEW | ScheduledProfileWindowStatus.RESOLVED:
                        return True
                return False
            case ScheduledProfileWindowStatus.IN_REVIEW:
                match next_:
                    case ScheduledProfileWindowStatus.RESOLVED | ScheduledProfileWindowStatus.ARCHIVED:
                        return True
                return False
            case ScheduledProfileWindowStatus.RESOLVED:
                return next_ == ScheduledProfileWindowStatus.REOPENED or next_ == ScheduledProfileWindowStatus.ARCHIVED
            case ScheduledProfileWindowStatus.REOPENED:
                match next_:
                    case ScheduledProfileWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledProfileWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled profile window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(self.maximum + self.score, 2)

    def copy(self) -> ScheduledProfileWindow:
        return ScheduledProfileWindow(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            score=self.score,
            amount=self.amount,
            maximum=self.maximum,
            ratio=self.ratio,
            rate=self.rate,
            currency=self.currency,
            source=self.source,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_profile_window(code: str, name: str) -> ScheduledProfileWindow:
    """Starts a scheduled profile window in status open."""
    return ScheduledProfileWindow(
        code=code,
        name=name,
        owner_team="",
        score=0.0,
        amount=0.0,
        maximum=0.0,
        ratio=0.0,
        rate=0.0,
        currency="",
        source="",
        dataset_id="",
        status=ScheduledProfileWindowStatus.OPEN,
    )


class ScheduledProfileWindowRule(Protocol):
    """A rule a scheduled profile window must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledProfileWindow) -> list[str]: ...


@dataclass
class ScheduledProfileWindowRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledProfileWindow) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ScheduledProfileWindowCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledProfileWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledProfileWindowOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ScheduledProfileWindow) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledProfileWindowCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledProfileWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledProfileWindowScoreRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledProfileWindow) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledProfileWindowValidator:
    """Runs every rule of a scheduled profile window."""

    rules: list[ScheduledProfileWindowRule]

    def validate(self, item: ScheduledProfileWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledProfileWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledProfileWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_profile_window_validator() -> ScheduledProfileWindowValidator:
    return ScheduledProfileWindowValidator(
        rules=[ScheduledProfileWindowRatioRangeRule(min=0.3, max=872.3), ScheduledProfileWindowCodeLengthRule(max_length=1000), ScheduledProfileWindowOwnerTeamLengthRule(max_length=3600), ScheduledProfileWindowCodePrefixRule(prefix="X"), ScheduledProfileWindowScoreRangeRule(min=8.5, max=4466.0)],
    )


class ScheduledProfileWindowStore(Protocol):
    """Keeps scheduled profile windows by code."""

    def find(self, code: str) -> ScheduledProfileWindow | None: ...

    def save(self, item: ScheduledProfileWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledProfileWindow]: ...


@dataclass
class MemoryScheduledProfileWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledProfileWindow]
    order: list[str]

    def find(self, code: str) -> ScheduledProfileWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledProfileWindow) -> None:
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

    def list(self) -> list[ScheduledProfileWindow]:
        out: list[ScheduledProfileWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_profile_window_store() -> ScheduledProfileWindowStore:
    return MemoryScheduledProfileWindowStore(items={}, order=[])


@dataclass
class CachedScheduledProfileWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledProfileWindowStore
    entries: dict[str, ScheduledProfileWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledProfileWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledProfileWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledProfileWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledProfileWindow]:
        return self.inner.list()


def new_cached_scheduled_profile_window_store(
    inner: MemoryScheduledProfileWindowStore,
    ttl: int,
    clock: Clock,
) -> ScheduledProfileWindowStore:
    return CachedScheduledProfileWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledProfileWindowQuery:
    """Selects scheduled profile windows. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledProfileWindow) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledProfileWindow]) -> list[ScheduledProfileWindow]:
        matched: list[ScheduledProfileWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_profile_windows(
    store: ScheduledProfileWindowStore,
    query: ScheduledProfileWindowQuery,
) -> list[ScheduledProfileWindow]:
    return query.apply(store.list())


class ScheduledProfileWindowAdjuster(Protocol):
    """One step of the scheduled profile window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledProfileWindow, value: float) -> float: ...


@dataclass
class CapScheduledProfileWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledProfileWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamScheduledProfileWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ScheduledProfileWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduledProfileWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledProfileWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledProfileWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledProfileWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledProfileWindowMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: ScheduledProfileWindow, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class FlaggedScheduledProfileWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledProfileWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledProfileWindowEngine:
    """Runs the scheduled profile window steps in order and keeps a trace of each."""

    steps: list[ScheduledProfileWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledProfileWindow) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledProfileWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_profile_window_engine(flags: Registry) -> ScheduledProfileWindowEngine:
    return ScheduledProfileWindowEngine(
        steps=[CapScheduledProfileWindowAdjuster(cap=7438.0), OwnerTeamScheduledProfileWindowAdjuster(factors={"south": 1.29}), TieredScheduledProfileWindowAdjuster(bounds=[6463.0, 7253.0], rates=[0.93, 1.01]), MinimumScheduledProfileWindowAdjuster(minimum=28.8), ScheduledProfileWindowMaximumOffsetAdjuster(weight=1.42), FlaggedScheduledProfileWindowAdjuster(flags=flags, flag="scheduled-profile-window-tiered", percent=-4.5)],
        trace=[],
        floor=3.5,
        ceiling=14973.3,
    )


@dataclass
class ScheduledProfileWindowView:
    """How screens and exports show a scheduled profile window."""

    code_text: str
    name: str
    owner_team: str
    score: str
    amount: str
    maximum: str
    ratio_text: str
    rate: str
    currency: str
    source: str
    dataset_id: str
    status_label: str


def to_scheduled_profile_window_view(item: ScheduledProfileWindow) -> ScheduledProfileWindowView:
    return ScheduledProfileWindowView(
        code_text=item.code,
        name=item.name,
        owner_team=truncate(item.owner_team, 40),
        score=format(item.score, ".2f"),
        amount=format(item.amount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        rate=format(item.rate, ".2f"),
        currency=truncate(item.currency, 120),
        source=item.source,
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_profile_window_views(items: list[ScheduledProfileWindow]) -> list[ScheduledProfileWindowView]:
    views: list[ScheduledProfileWindowView] = []
    for item in items:
        views.append(to_scheduled_profile_window_view(item))
    return views


def sum_scheduled_profile_window_view(view: ScheduledProfileWindowView) -> float:
    parsed_score = float(view.score)
    parsed_amount = float(view.amount)
    parsed_maximum = float(view.maximum)
    return parsed_score + parsed_amount + parsed_maximum


@dataclass
class ScheduledProfileWindowManager:
    """Moves scheduled profile windows through their life cycle and keeps a journal of what it did."""

    store: ScheduledProfileWindowStore
    validator: ScheduledProfileWindowValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledProfileWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled profile window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledProfileWindowStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled profile window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledProfileWindowStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled profile window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_profile_window_manager(
    store: ScheduledProfileWindowStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledProfileWindowManager:
    return ScheduledProfileWindowManager(
        store=store,
        validator=default_scheduled_profile_window_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_profile_window_engine(flags),
    )


def scheduled_profile_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_scheduled_profile_window(score: float) -> str:
    """Names the band a scheduled profile window score falls in."""
    if score < 9.7:
        return "high"
    if score < 58.9:
        return "medium"
    if score < 95.3:
        return "low"
    return "minimal"


def summarize_incident_forecasts_for_window(items: list[IncidentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_scheduled_profile_windows_from_forecast(items: list[IncidentForecast]) -> list[ScheduledProfileWindow]:
    out: list[ScheduledProfileWindow] = []
    for item in items:
        derived = new_scheduled_profile_window(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_scheduled_profile_window(item: ScheduledProfileWindow) -> float:
    return incident_variance_weight(3, True)
