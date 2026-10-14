"""Global expectation exceptions: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_record.seasonal_expectation_manifest import (
    SeasonalExpectationManifest,
)
from acme_data.domains.quality.expectation.expectation_record.weighted_expectation_assignment import (
    weighted_expectation_assignment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalExpectationExceptionStatus(StrEnum):
    """Where a global expectation exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalExpectationException:
    """The record of a global expectation exception and its current status."""

    code: str
    name: str
    cost: float
    null_ratio: float
    window_days: int
    grace_days: int
    attributes: dict[str, str]
    drift: float
    contact_email: str
    rate: float
    revision: int
    status: GlobalExpectationExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExpectationExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalExpectationExceptionStatus) -> bool:
        match self.status:
            case GlobalExpectationExceptionStatus.CREATED:
                return next_ == GlobalExpectationExceptionStatus.VALIDATED or next_ == GlobalExpectationExceptionStatus.RETIRED
            case GlobalExpectationExceptionStatus.VALIDATED:
                return next_ == GlobalExpectationExceptionStatus.PUBLISHED or next_ == GlobalExpectationExceptionStatus.RETIRED
            case GlobalExpectationExceptionStatus.PUBLISHED:
                match next_:
                    case GlobalExpectationExceptionStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExpectationExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global expectation exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.grace_days) * self.drift, 2)

    def copy(self) -> GlobalExpectationException:
        return GlobalExpectationException(
            code=self.code,
            name=self.name,
            cost=self.cost,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            grace_days=self.grace_days,
            attributes=self.attributes,
            drift=self.drift,
            contact_email=self.contact_email,
            rate=self.rate,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_expectation_exception(code: str, name: str) -> GlobalExpectationException:
    """Starts a global expectation exception in status created."""
    return GlobalExpectationException(
        code=code,
        name=name,
        cost=0.0,
        null_ratio=0.0,
        window_days=0,
        grace_days=0,
        attributes={},
        drift=0.0,
        contact_email="",
        rate=0.0,
        revision=0,
        status=GlobalExpectationExceptionStatus.CREATED,
    )


class GlobalExpectationExceptionRule(Protocol):
    """A rule a global expectation exception must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExpectationException) -> list[str]: ...


@dataclass
class GlobalExpectationExceptionCodePrefixRule:
    prefix: str

    def check(self, item: GlobalExpectationException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalExpectationExceptionRequiredContactEmailRule:
    message: str

    def check(self, item: GlobalExpectationException) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExpectationExceptionNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalExpectationException) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalExpectationExceptionRequiredNameRule:
    message: str

    def check(self, item: GlobalExpectationException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExpectationExceptionValidator:
    """Runs every rule of a global expectation exception."""

    rules: list[GlobalExpectationExceptionRule]

    def validate(self, item: GlobalExpectationException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalExpectationException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExpectationException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_expectation_exception_validator() -> GlobalExpectationExceptionValidator:
    return GlobalExpectationExceptionValidator(
        rules=[GlobalExpectationExceptionCodePrefixRule(prefix="X"), GlobalExpectationExceptionRequiredContactEmailRule(message="global expectation exception needs a value"), GlobalExpectationExceptionNullRatioRangeRule(min=3.9, max=3878.3), GlobalExpectationExceptionRequiredNameRule(message="global expectation exception needs a value")],
    )


class GlobalExpectationExceptionStore(Protocol):
    """Keeps global expectation exceptions by code."""

    def find(self, code: str) -> GlobalExpectationException | None: ...

    def save(self, item: GlobalExpectationException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExpectationException]: ...


@dataclass
class MemoryGlobalExpectationExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExpectationException]
    order: list[str]

    def find(self, code: str) -> GlobalExpectationException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExpectationException) -> None:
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

    def list(self) -> list[GlobalExpectationException]:
        out: list[GlobalExpectationException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_expectation_exception_store() -> GlobalExpectationExceptionStore:
    return MemoryGlobalExpectationExceptionStore(items={}, order=[])


@dataclass
class CachedGlobalExpectationExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExpectationExceptionStore
    entries: dict[str, GlobalExpectationException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExpectationException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExpectationException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExpectationException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExpectationException]:
        return self.inner.list()


def new_cached_global_expectation_exception_store(
    inner: MemoryGlobalExpectationExceptionStore,
    ttl: int,
    clock: Clock,
) -> GlobalExpectationExceptionStore:
    return CachedGlobalExpectationExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExpectationExceptionQuery:
    """Selects global expectation exceptions. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExpectationException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExpectationException]) -> list[GlobalExpectationException]:
        matched: list[GlobalExpectationException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_expectation_exceptions(
    store: GlobalExpectationExceptionStore,
    query: GlobalExpectationExceptionQuery,
) -> list[GlobalExpectationException]:
    return query.apply(store.list())


@dataclass
class GlobalExpectationExceptionReport:
    """Totals of global expectation exceptions by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_global_expectation_exception_report(
    title: str,
    items: list[GlobalExpectationException],
    clock: Clock,
) -> GlobalExpectationExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalExpectationExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_expectation_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_expectation_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64850.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64850.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_expectation_manifests_for_exception(
    items: list[SeasonalExpectationManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_global_expectation_exceptions_from_manifest(
    items: list[SeasonalExpectationManifest],
) -> list[GlobalExpectationException]:
    out: list[GlobalExpectationException] = []
    for item in items:
        derived = new_global_expectation_exception(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_global_expectation_exception(item: GlobalExpectationException) -> str:
    return weighted_expectation_assignment_bucket(item.projected_total())
