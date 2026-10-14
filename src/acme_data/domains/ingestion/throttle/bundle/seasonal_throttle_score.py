"""Seasonal throttle scores: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalThrottleScoreStatus(StrEnum):
    """Where a seasonal throttle score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalThrottleScore:
    """A seasonal throttle score. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    active: bool
    maximum: float
    duration_minutes: int
    status: SeasonalThrottleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalThrottleScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalThrottleScoreStatus) -> bool:
        match self.status:
            case SeasonalThrottleScoreStatus.PROPOSED:
                match next_:
                    case SeasonalThrottleScoreStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalThrottleScoreStatus.APPROVED:
                match next_:
                    case SeasonalThrottleScoreStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalThrottleScoreStatus.REJECTED:
                return next_ == SeasonalThrottleScoreStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalThrottleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal throttle score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal throttle score'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.duration_minutes) + self.maximum, 2)

    def copy(self) -> SeasonalThrottleScore:
        return SeasonalThrottleScore(
            code=self.code,
            title=self.title,
            summary=self.summary,
            active=self.active,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_throttle_score(code: str, title: str) -> SeasonalThrottleScore:
    """Starts a seasonal throttle score in status proposed."""
    return SeasonalThrottleScore(
        code=code,
        title=title,
        summary="",
        active=False,
        maximum=0.0,
        duration_minutes=0,
        status=SeasonalThrottleScoreStatus.PROPOSED,
    )


class SeasonalThrottleScoreRule(Protocol):
    """A rule a seasonal throttle score must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalThrottleScore) -> list[str]: ...


@dataclass
class SeasonalThrottleScoreSummaryLengthRule:
    max_length: int

    def check(self, item: SeasonalThrottleScore) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalThrottleScoreTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalThrottleScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalThrottleScoreAllowedTitleRule:
    allowed: list[str]

    def check(self, item: SeasonalThrottleScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class SeasonalThrottleScoreRequiredSummaryRule:
    message: str

    def check(self, item: SeasonalThrottleScore) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalThrottleScoreValidator:
    """Runs every rule of a seasonal throttle score."""

    rules: list[SeasonalThrottleScoreRule]

    def validate(self, item: SeasonalThrottleScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalThrottleScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalThrottleScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_throttle_score_validator() -> SeasonalThrottleScoreValidator:
    return SeasonalThrottleScoreValidator(
        rules=[SeasonalThrottleScoreSummaryLengthRule(max_length=1000), SeasonalThrottleScoreTitleLengthRule(max_length=255), SeasonalThrottleScoreAllowedTitleRule(allowed=["lenient", "scheduled", "legacy"]), SeasonalThrottleScoreRequiredSummaryRule(message="seasonal throttle score needs an entry")],
    )


class SeasonalThrottleScoreStore(Protocol):
    """Keeps seasonal throttle scores by code."""

    def find(self, code: str) -> SeasonalThrottleScore | None: ...

    def save(self, item: SeasonalThrottleScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalThrottleScore]: ...


@dataclass
class MemorySeasonalThrottleScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalThrottleScore]
    order: list[str]

    def find(self, code: str) -> SeasonalThrottleScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalThrottleScore) -> None:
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

    def list(self) -> list[SeasonalThrottleScore]:
        out: list[SeasonalThrottleScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_throttle_score_store() -> SeasonalThrottleScoreStore:
    return MemorySeasonalThrottleScoreStore(items={}, order=[])


@dataclass
class CachedSeasonalThrottleScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalThrottleScoreStore
    entries: dict[str, SeasonalThrottleScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalThrottleScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalThrottleScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalThrottleScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalThrottleScore]:
        return self.inner.list()


def new_cached_seasonal_throttle_score_store(
    inner: MemorySeasonalThrottleScoreStore,
    ttl: int,
    clock: Clock,
) -> SeasonalThrottleScoreStore:
    return CachedSeasonalThrottleScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalThrottleScoreQuery:
    """Selects seasonal throttle scores. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalThrottleScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalThrottleScore]) -> list[SeasonalThrottleScore]:
        matched: list[SeasonalThrottleScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_throttle_scores(
    store: SeasonalThrottleScoreStore,
    query: SeasonalThrottleScoreQuery,
) -> list[SeasonalThrottleScore]:
    return query.apply(store.list())


class SeasonalThrottleScoreFactor(Protocol):
    """One step of the seasonal throttle score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalThrottleScore, value: float) -> float: ...


@dataclass
class CapSeasonalThrottleScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalThrottleScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleSeasonalThrottleScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalThrottleScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalThrottleScoreMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: SeasonalThrottleScore, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class FlaggedSeasonalThrottleScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalThrottleScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalThrottleScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalThrottleScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSeasonalThrottleScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalThrottleScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalThrottleScoreEngine:
    """Runs the seasonal throttle score steps in order and keeps a trace of each."""

    steps: list[SeasonalThrottleScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalThrottleScore) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[SeasonalThrottleScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_throttle_score_engine(flags: Registry) -> SeasonalThrottleScoreEngine:
    return SeasonalThrottleScoreEngine(
        steps=[CapSeasonalThrottleScoreAdjuster(cap=18083.0), TitleSeasonalThrottleScoreAdjuster(factors={"online": 0.89}), SeasonalThrottleScoreMaximumOffsetAdjuster(weight=0.7), FlaggedSeasonalThrottleScoreAdjuster(flags=flags, flag="seasonal-throttle-score-scheduled", percent=4.0), MinimumSeasonalThrottleScoreAdjuster(minimum=29.5), RoundingSeasonalThrottleScoreAdjuster(step=0.5)],
        trace=[],
        floor=4.4,
        ceiling=34790.5,
    )


@dataclass
class SeasonalThrottleScoreView:
    """How screens and exports show a seasonal throttle score."""

    code: str
    title: str
    summary: str
    active: str
    maximum: str
    duration_minutes_text: str
    status_label: str


def to_seasonal_throttle_score_view(item: SeasonalThrottleScore) -> SeasonalThrottleScoreView:
    return SeasonalThrottleScoreView(
        code=item.code,
        title=item.title,
        summary=item.summary,
        active=f"{item.active}",
        maximum=format(item.maximum, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_throttle_score_views(items: list[SeasonalThrottleScore]) -> list[SeasonalThrottleScoreView]:
    views: list[SeasonalThrottleScoreView] = []
    for item in items:
        views.append(to_seasonal_throttle_score_view(item))
    return views


def sum_seasonal_throttle_score_view(view: SeasonalThrottleScoreView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_maximum + float(parsed_duration_minutes)


@dataclass
class SeasonalThrottleScoreReport:
    """Totals of seasonal throttle scores by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_seasonal_throttle_score_report(
    title: str,
    items: list[SeasonalThrottleScore],
    clock: Clock,
) -> SeasonalThrottleScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalThrottleScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalThrottleScoreCoordinator:
    """Moves seasonal throttle scores through their life cycle and keeps a journal of what it did."""

    store: SeasonalThrottleScoreStore
    validator: SeasonalThrottleScoreValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalThrottleScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal throttle score {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalThrottleScoreStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal throttle score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalThrottleScoreStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal throttle score {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_throttle_score_coordinator(
    store: SeasonalThrottleScoreStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalThrottleScoreCoordinator:
    return SeasonalThrottleScoreCoordinator(
        store=store,
        validator=default_seasonal_throttle_score_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_throttle_score_engine(flags),
    )


def seasonal_throttle_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_seasonal_throttle_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
