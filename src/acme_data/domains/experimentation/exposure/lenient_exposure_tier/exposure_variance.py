"""Exposure variances: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExposureVarianceStatus(StrEnum):
    """Where a exposure variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExposureVariance:
    """A exposure variance as the exposure team keeps it."""

    code: str
    label: str
    owner_team: str
    approved: bool
    ceiling: float
    accuracy: float
    summary: str
    status: ExposureVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExposureVarianceStatus) -> bool:
        match self.status:
            case ExposureVarianceStatus.OPEN:
                match next_:
                    case ExposureVarianceStatus.RESOLVED | ExposureVarianceStatus.REOPENED:
                        return True
                return False
            case ExposureVarianceStatus.IN_REVIEW:
                return next_ == ExposureVarianceStatus.REOPENED
            case ExposureVarianceStatus.RESOLVED:
                match next_:
                    case ExposureVarianceStatus.REOPENED | ExposureVarianceStatus.ARCHIVED:
                        return True
                return False
            case ExposureVarianceStatus.REOPENED:
                return next_ == ExposureVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: ExposureVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'exposure variance'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.accuracy + self.ceiling, 2)

    def copy(self) -> ExposureVariance:
        return ExposureVariance(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            approved=self.approved,
            ceiling=self.ceiling,
            accuracy=self.accuracy,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_exposure_variance(code: str, label: str) -> ExposureVariance:
    """Starts a exposure variance in status open."""
    return ExposureVariance(
        code=code,
        label=label,
        owner_team="",
        approved=False,
        ceiling=0.0,
        accuracy=0.0,
        summary="",
        status=ExposureVarianceStatus.OPEN,
    )


class ExposureVarianceRule(Protocol):
    """A rule a exposure variance must pass. Check returns its problems, or none."""

    def check(self, item: ExposureVariance) -> list[str]: ...


@dataclass
class ExposureVarianceCodeLengthRule:
    max_length: int

    def check(self, item: ExposureVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureVarianceCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ExposureVariance) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ExposureVarianceSummaryLengthRule:
    max_length: int

    def check(self, item: ExposureVariance) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureVarianceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ExposureVariance) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureVarianceValidator:
    """Runs every rule of a exposure variance."""

    rules: list[ExposureVarianceRule]

    def validate(self, item: ExposureVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_variance_validator() -> ExposureVarianceValidator:
    return ExposureVarianceValidator(
        rules=[ExposureVarianceCodeLengthRule(max_length=1000), ExposureVarianceCeilingRangeRule(min=8.5, max=4759.0), ExposureVarianceSummaryLengthRule(max_length=32), ExposureVarianceOwnerTeamLengthRule(max_length=80)],
    )


class ExposureVarianceStore(Protocol):
    """Keeps exposure variances by code."""

    def find(self, code: str) -> ExposureVariance | None: ...

    def save(self, item: ExposureVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureVariance]: ...


@dataclass
class MemoryExposureVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureVariance]
    order: list[str]

    def find(self, code: str) -> ExposureVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureVariance) -> None:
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

    def list(self) -> list[ExposureVariance]:
        out: list[ExposureVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_variance_store() -> ExposureVarianceStore:
    return MemoryExposureVarianceStore(items={}, order=[])


@dataclass
class CachedExposureVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureVarianceStore
    entries: dict[str, ExposureVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureVariance]:
        return self.inner.list()


def new_cached_exposure_variance_store(
    inner: MemoryExposureVarianceStore,
    ttl: int,
    clock: Clock,
) -> ExposureVarianceStore:
    return CachedExposureVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureVarianceQuery:
    """Selects exposure variances. Empty fields match all."""

    owner_team: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureVariance]) -> list[ExposureVariance]:
        matched: list[ExposureVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_variances(store: ExposureVarianceStore, query: ExposureVarianceQuery) -> list[ExposureVariance]:
    return query.apply(store.list())


@dataclass
class ExposureVarianceView:
    """How screens and exports show a exposure variance."""

    code: str
    label: str
    owner_team_text: str
    approved_text: str
    ceiling: str
    accuracy: str
    summary: str
    status_label: str


def to_exposure_variance_view(item: ExposureVariance) -> ExposureVarianceView:
    return ExposureVarianceView(
        code=truncate(item.code, 40),
        label=item.label,
        owner_team_text=item.owner_team,
        approved_text=f"{item.approved}",
        ceiling=format(item.ceiling, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_exposure_variance_views(items: list[ExposureVariance]) -> list[ExposureVarianceView]:
    views: list[ExposureVarianceView] = []
    for item in items:
        views.append(to_exposure_variance_view(item))
    return views


def sum_exposure_variance_view(view: ExposureVarianceView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_accuracy = float(view.accuracy)
    return parsed_ceiling + parsed_accuracy


@dataclass
class ExposureVarianceReport:
    """Totals of exposure variances by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_exposure_variance_report(
    title: str,
    items: list[ExposureVariance],
    clock: Clock,
) -> ExposureVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExposureVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureVarianceService:
    """Moves exposure variances through their life cycle and keeps a journal of what it did."""

    store: ExposureVarianceStore
    validator: ExposureVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_exposure_variance_service(store: ExposureVarianceStore, clock: Clock) -> ExposureVarianceService:
    return ExposureVarianceService(
        store=store,
        validator=default_exposure_variance_validator(),
        clock=clock,
        journal=[],
    )


def classify_exposure_variance(score: float) -> str:
    """Names the band a exposure variance score falls in."""
    if score < 19.7:
        return "low"
    if score < 32.8:
        return "critical"
    return "elevated"


def normalize_exposure_variance_code(code: str) -> str:
    """Puts a exposure variance code in its canonical EV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EV-"):
        return clean
    return f"EV-{clean.replace(' ', '-')}"


def probe_exposure_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
