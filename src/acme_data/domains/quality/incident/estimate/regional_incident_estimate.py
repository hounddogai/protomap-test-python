"""Regional incident estimates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalIncidentEstimateStatus(StrEnum):
    """Where a regional incident estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalIncidentEstimate:
    """The record of a regional incident estimate and its current status."""

    code: str
    title: str
    owner_team: str
    freshness_hours: int
    quantity: int
    retries: int
    tags: list[str]
    reviewer: str
    grace_days: int
    locale: str
    row_count: int
    status: RegionalIncidentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIncidentEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalIncidentEstimateStatus) -> bool:
        match self.status:
            case RegionalIncidentEstimateStatus.PLANNED:
                return next_ == RegionalIncidentEstimateStatus.CANCELLED
            case RegionalIncidentEstimateStatus.SCHEDULED:
                match next_:
                    case RegionalIncidentEstimateStatus.CANCELLED:
                        return True
                return False
            case RegionalIncidentEstimateStatus.IN_PROGRESS:
                return next_ == RegionalIncidentEstimateStatus.COMPLETED
            case RegionalIncidentEstimateStatus.COMPLETED:
                match next_:
                    case RegionalIncidentEstimateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalIncidentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional incident estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(float(self.retries) * float(self.row_count), 2)

    def copy(self) -> RegionalIncidentEstimate:
        return RegionalIncidentEstimate(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            quantity=self.quantity,
            retries=self.retries,
            tags=self.tags,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            locale=self.locale,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_incident_estimate(code: str, title: str) -> RegionalIncidentEstimate:
    """Starts a regional incident estimate in status planned."""
    return RegionalIncidentEstimate(
        code=code,
        title=title,
        owner_team="",
        freshness_hours=0,
        quantity=0,
        retries=0,
        tags=[],
        reviewer="",
        grace_days=0,
        locale="",
        row_count=0,
        status=RegionalIncidentEstimateStatus.PLANNED,
    )


class RegionalIncidentEstimateRule(Protocol):
    """A rule a regional incident estimate must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIncidentEstimate) -> list[str]: ...


@dataclass
class RegionalIncidentEstimateRequiredCodeRule:
    message: str

    def check(self, item: RegionalIncidentEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIncidentEstimateGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalIncidentEstimate) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class RegionalIncidentEstimateTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RegionalIncidentEstimate) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RegionalIncidentEstimateTitleLengthRule:
    max_length: int

    def check(self, item: RegionalIncidentEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalIncidentEstimateValidator:
    """Runs every rule of a regional incident estimate."""

    rules: list[RegionalIncidentEstimateRule]

    def validate(self, item: RegionalIncidentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalIncidentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIncidentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_incident_estimate_validator() -> RegionalIncidentEstimateValidator:
    return RegionalIncidentEstimateValidator(
        rules=[RegionalIncidentEstimateRequiredCodeRule(message="regional incident estimate needs this field"), RegionalIncidentEstimateGraceDaysRangeRule(min=1000, max=3600), RegionalIncidentEstimateTagsLimitRule(max_count=80, banned=["fallback", "regional"]), RegionalIncidentEstimateTitleLengthRule(max_length=120)],
    )


class RegionalIncidentEstimateStore(Protocol):
    """Keeps regional incident estimates by code."""

    def find(self, code: str) -> RegionalIncidentEstimate | None: ...

    def save(self, item: RegionalIncidentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIncidentEstimate]: ...


@dataclass
class MemoryRegionalIncidentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIncidentEstimate]
    order: list[str]

    def find(self, code: str) -> RegionalIncidentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIncidentEstimate) -> None:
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

    def list(self) -> list[RegionalIncidentEstimate]:
        out: list[RegionalIncidentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_incident_estimate_store() -> RegionalIncidentEstimateStore:
    return MemoryRegionalIncidentEstimateStore(items={}, order=[])


@dataclass
class CachedRegionalIncidentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIncidentEstimateStore
    entries: dict[str, RegionalIncidentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIncidentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIncidentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIncidentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIncidentEstimate]:
        return self.inner.list()


def new_cached_regional_incident_estimate_store(
    inner: MemoryRegionalIncidentEstimateStore,
    ttl: int,
    clock: Clock,
) -> RegionalIncidentEstimateStore:
    return CachedRegionalIncidentEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIncidentEstimateQuery:
    """Selects regional incident estimates. Empty fields match all."""

    owner_team: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIncidentEstimate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIncidentEstimate]) -> list[RegionalIncidentEstimate]:
        matched: list[RegionalIncidentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_incident_estimates(
    store: RegionalIncidentEstimateStore,
    query: RegionalIncidentEstimateQuery,
) -> list[RegionalIncidentEstimate]:
    return query.apply(store.list())


class RegionalIncidentEstimateStep(Protocol):
    """One step of the regional incident estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalIncidentEstimate, value: float) -> float: ...


@dataclass
class TieredRegionalIncidentEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalIncidentEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalIncidentEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalIncidentEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalIncidentEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalIncidentEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalIncidentEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalIncidentEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalIncidentEstimateRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RegionalIncidentEstimate, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RegionalIncidentEstimateEngine:
    """Runs the regional incident estimate steps in order and keeps a trace of each."""

    steps: list[RegionalIncidentEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalIncidentEstimate) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalIncidentEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_incident_estimate_engine(flags: Registry) -> RegionalIncidentEstimateEngine:
    return RegionalIncidentEstimateEngine(
        steps=[TieredRegionalIncidentEstimateAdjuster(bounds=[262.0, 1095.0, 5554.0, 9523.0], rates=[0.81, 1.16, 1.12, 1.19]), FlaggedRegionalIncidentEstimateAdjuster(flags=flags, flag="regional-incident-estimate-fallback", percent=3.3), RoundingRegionalIncidentEstimateAdjuster(step=1.0), PercentRegionalIncidentEstimateAdjuster(percent=-1.7), RegionalIncidentEstimateRetriesOffsetAdjuster(weight=1.34)],
        trace=[],
        floor=0.7,
        ceiling=85878.4,
    )


@dataclass
class RegionalIncidentEstimateView:
    """How screens and exports show a regional incident estimate."""

    code: str
    title_text: str
    owner_team_text: str
    freshness_hours: str
    quantity: str
    retries_text: str
    reviewer_text: str
    grace_days_text: str
    locale: str
    row_count: str
    status_label: str


def to_regional_incident_estimate_view(item: RegionalIncidentEstimate) -> RegionalIncidentEstimateView:
    return RegionalIncidentEstimateView(
        code=item.code,
        title_text=item.title,
        owner_team_text=item.owner_team,
        freshness_hours=str(item.freshness_hours),
        quantity=str(item.quantity),
        retries_text=str(item.retries),
        reviewer_text=item.reviewer,
        grace_days_text=str(item.grace_days),
        locale=item.locale,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_regional_incident_estimate_views(
    items: list[RegionalIncidentEstimate],
) -> list[RegionalIncidentEstimateView]:
    views: list[RegionalIncidentEstimateView] = []
    for item in items:
        views.append(to_regional_incident_estimate_view(item))
    return views


def sum_regional_incident_estimate_view(view: RegionalIncidentEstimateView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_quantity = int(view.quantity)
    parsed_retries = int(view.retries_text)
    return float(parsed_freshness_hours) + float(parsed_quantity) + float(parsed_retries)


@dataclass
class RegionalIncidentEstimateCoordinator:
    """Moves regional incident estimates through their life cycle and keeps a journal of what it did."""

    store: RegionalIncidentEstimateStore
    validator: RegionalIncidentEstimateValidator
    clock: Clock
    journal: list[str]
    engine: RegionalIncidentEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional incident estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalIncidentEstimateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional incident estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalIncidentEstimateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional incident estimate {code} not found")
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


def new_regional_incident_estimate_coordinator(
    store: RegionalIncidentEstimateStore,
    clock: Clock,
    flags: Registry,
) -> RegionalIncidentEstimateCoordinator:
    return RegionalIncidentEstimateCoordinator(
        store=store,
        validator=default_regional_incident_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_incident_estimate_engine(flags),
    )


def regional_incident_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_regional_incident_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_incident_estimate(score: float) -> str:
    """Names the band a regional incident estimate score falls in."""
    if score < 1.8:
        return "elevated"
    if score < 40.7:
        return "watch"
    if score < 52.6:
        return "high"
    return "critical"
