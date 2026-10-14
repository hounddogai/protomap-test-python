"""Seasonal parameter reservations: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notice.notebook_notice import NotebookNotice, notebook_notice_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalParameterReservationStatus(StrEnum):
    """Where a seasonal parameter reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalParameterReservation:
    """One seasonal parameter reservation, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    job_id: str
    freshness_hours: int
    status: SeasonalParameterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalParameterReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalParameterReservationStatus) -> bool:
        match self.status:
            case SeasonalParameterReservationStatus.OPEN:
                return next_ == SeasonalParameterReservationStatus.IN_REVIEW or next_ == SeasonalParameterReservationStatus.REOPENED
            case SeasonalParameterReservationStatus.IN_REVIEW:
                return next_ == SeasonalParameterReservationStatus.RESOLVED or next_ == SeasonalParameterReservationStatus.ARCHIVED
            case SeasonalParameterReservationStatus.RESOLVED:
                match next_:
                    case SeasonalParameterReservationStatus.ARCHIVED:
                        return True
                return False
            case SeasonalParameterReservationStatus.REOPENED:
                match next_:
                    case SeasonalParameterReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalParameterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal parameter reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.freshness_hours) * float(self.watermark), 2)

    def copy(self) -> SeasonalParameterReservation:
        return SeasonalParameterReservation(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            job_id=self.job_id,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_parameter_reservation(code: str, title: str) -> SeasonalParameterReservation:
    """Starts a seasonal parameter reservation in status open."""
    return SeasonalParameterReservation(
        code=code,
        title=title,
        watermark=0,
        job_id="",
        freshness_hours=0,
        status=SeasonalParameterReservationStatus.OPEN,
    )


class SeasonalParameterReservationRule(Protocol):
    """A rule a seasonal parameter reservation must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalParameterReservation) -> list[str]: ...


@dataclass
class SeasonalParameterReservationRequiredCodeRule:
    message: str

    def check(self, item: SeasonalParameterReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalParameterReservationJobIdLengthRule:
    max_length: int

    def check(self, item: SeasonalParameterReservation) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalParameterReservationCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalParameterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalParameterReservationRequiredJobIdRule:
    message: str

    def check(self, item: SeasonalParameterReservation) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalParameterReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalParameterReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class SeasonalParameterReservationValidator:
    """Runs every rule of a seasonal parameter reservation."""

    rules: list[SeasonalParameterReservationRule]

    def validate(self, item: SeasonalParameterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalParameterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalParameterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_parameter_reservation_validator() -> SeasonalParameterReservationValidator:
    return SeasonalParameterReservationValidator(
        rules=[SeasonalParameterReservationRequiredCodeRule(message="seasonal parameter reservation needs an entry"), SeasonalParameterReservationJobIdLengthRule(max_length=86400), SeasonalParameterReservationCodeLengthRule(max_length=1000), SeasonalParameterReservationRequiredJobIdRule(message="seasonal parameter reservation needs this field"), SeasonalParameterReservationAllowedCodeRule(allowed=["lenient", "fallback"])],
    )


class SeasonalParameterReservationStore(Protocol):
    """Keeps seasonal parameter reservations by code."""

    def find(self, code: str) -> SeasonalParameterReservation | None: ...

    def save(self, item: SeasonalParameterReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalParameterReservation]: ...


@dataclass
class MemorySeasonalParameterReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalParameterReservation]
    order: list[str]

    def find(self, code: str) -> SeasonalParameterReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalParameterReservation) -> None:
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

    def list(self) -> list[SeasonalParameterReservation]:
        out: list[SeasonalParameterReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_parameter_reservation_store() -> SeasonalParameterReservationStore:
    return MemorySeasonalParameterReservationStore(items={}, order=[])


@dataclass
class CachedSeasonalParameterReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalParameterReservationStore
    entries: dict[str, SeasonalParameterReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalParameterReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalParameterReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalParameterReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalParameterReservation]:
        return self.inner.list()


def new_cached_seasonal_parameter_reservation_store(
    inner: MemorySeasonalParameterReservationStore,
    ttl: int,
    clock: Clock,
) -> SeasonalParameterReservationStore:
    return CachedSeasonalParameterReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalParameterReservationQuery:
    """Selects seasonal parameter reservations. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalParameterReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalParameterReservation]) -> list[SeasonalParameterReservation]:
        matched: list[SeasonalParameterReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_parameter_reservations(
    store: SeasonalParameterReservationStore,
    query: SeasonalParameterReservationQuery,
) -> list[SeasonalParameterReservation]:
    return query.apply(store.list())


class SeasonalParameterReservationStep(Protocol):
    """One step of the seasonal parameter reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalParameterReservation, value: float) -> float: ...


@dataclass
class SeasonalParameterReservationWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: SeasonalParameterReservation, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentSeasonalParameterReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalParameterReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalParameterReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalParameterReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleSeasonalParameterReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalParameterReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalParameterReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalParameterReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalParameterReservationEngine:
    """Runs the seasonal parameter reservation steps in order and keeps a trace of each."""

    steps: list[SeasonalParameterReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalParameterReservation) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[SeasonalParameterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_parameter_reservation_engine() -> SeasonalParameterReservationEngine:
    return SeasonalParameterReservationEngine(
        steps=[SeasonalParameterReservationWatermarkOffsetAdjuster(weight=1.99), PercentSeasonalParameterReservationAdjuster(percent=23.5), CapSeasonalParameterReservationAdjuster(cap=12112.0), TitleSeasonalParameterReservationAdjuster(factors={"online": 1.2, "west": 1.37}), MinimumSeasonalParameterReservationAdjuster(minimum=47.7)],
        trace=[],
        floor=0.1,
        ceiling=79829.5,
    )


@dataclass
class SeasonalParameterReservationView:
    """How screens and exports show a seasonal parameter reservation."""

    code: str
    title: str
    watermark_text: str
    job_id: str
    freshness_hours: str
    status_label: str


def to_seasonal_parameter_reservation_view(item: SeasonalParameterReservation) -> SeasonalParameterReservationView:
    return SeasonalParameterReservationView(
        code=item.code,
        title=item.title,
        watermark_text=str(item.watermark),
        job_id=item.job_id,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_parameter_reservation_views(
    items: list[SeasonalParameterReservation],
) -> list[SeasonalParameterReservationView]:
    views: list[SeasonalParameterReservationView] = []
    for item in items:
        views.append(to_seasonal_parameter_reservation_view(item))
    return views


def sum_seasonal_parameter_reservation_view(view: SeasonalParameterReservationView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_watermark) + float(parsed_freshness_hours)


@dataclass
class SeasonalParameterReservationReport:
    """Totals of seasonal parameter reservations by title."""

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


def build_seasonal_parameter_reservation_report(
    title: str,
    items: list[SeasonalParameterReservation],
    clock: Clock,
) -> SeasonalParameterReservationReport:
    groups: dict[str, list[SeasonalParameterReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalParameterReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return SeasonalParameterReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalParameterReservationCoordinator:
    """Moves seasonal parameter reservations through their life cycle and keeps a journal of what it did."""

    store: SeasonalParameterReservationStore
    validator: SeasonalParameterReservationValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalParameterReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal parameter reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalParameterReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal parameter reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalParameterReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal parameter reservation {code} not found")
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


def new_seasonal_parameter_reservation_coordinator(
    store: SeasonalParameterReservationStore,
    clock: Clock,
) -> SeasonalParameterReservationCoordinator:
    return SeasonalParameterReservationCoordinator(
        store=store,
        validator=default_seasonal_parameter_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_parameter_reservation_engine(),
    )


def seasonal_parameter_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def seasonal_parameter_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_notebook_notices_for_reservation(items: list[NotebookNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_seasonal_parameter_reservations_from_notice(
    items: list[NotebookNotice],
) -> list[SeasonalParameterReservation]:
    out: list[SeasonalParameterReservation] = []
    for item in items:
        derived = new_seasonal_parameter_reservation(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_seasonal_parameter_reservation(item: SeasonalParameterReservation) -> str:
    return notebook_notice_bucket(item.adjusted_value())
