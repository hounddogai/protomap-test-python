"""Seasonal incident exceptions: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.schedule.rolling_expectation_manifest import (
    RollingExpectationManifest,
    normalize_rolling_expectation_manifest_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalIncidentExceptionStatus(StrEnum):
    """Where a seasonal incident exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalIncidentException:
    """One seasonal incident exception, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    reviewer: str
    ceiling: float
    version: int
    sequence: int
    status: SeasonalIncidentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalIncidentExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalIncidentExceptionStatus) -> bool:
        match self.status:
            case SeasonalIncidentExceptionStatus.REQUESTED:
                match next_:
                    case SeasonalIncidentExceptionStatus.EXPIRED:
                        return True
                return False
            case SeasonalIncidentExceptionStatus.GRANTED:
                match next_:
                    case SeasonalIncidentExceptionStatus.REVOKED | SeasonalIncidentExceptionStatus.EXPIRED:
                        return True
                return False
            case SeasonalIncidentExceptionStatus.REVOKED:
                return next_ == SeasonalIncidentExceptionStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalIncidentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal incident exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(self.ceiling * float(self.version), 2)

    def copy(self) -> SeasonalIncidentException:
        return SeasonalIncidentException(
            code=self.code,
            label=self.label,
            region=self.region,
            reviewer=self.reviewer,
            ceiling=self.ceiling,
            version=self.version,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_incident_exception(code: str, label: str) -> SeasonalIncidentException:
    """Starts a seasonal incident exception in status requested."""
    return SeasonalIncidentException(
        code=code,
        label=label,
        region="",
        reviewer="",
        ceiling=0.0,
        version=0,
        sequence=0,
        status=SeasonalIncidentExceptionStatus.REQUESTED,
    )


class SeasonalIncidentExceptionRule(Protocol):
    """A rule a seasonal incident exception must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalIncidentException) -> list[str]: ...


@dataclass
class SeasonalIncidentExceptionRequiredLabelRule:
    message: str

    def check(self, item: SeasonalIncidentException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIncidentExceptionVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalIncidentException) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalIncidentExceptionReviewerLengthRule:
    max_length: int

    def check(self, item: SeasonalIncidentException) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalIncidentExceptionSequenceRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalIncidentException) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class SeasonalIncidentExceptionRequiredRegionRule:
    message: str

    def check(self, item: SeasonalIncidentException) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIncidentExceptionAllowedRegionRule:
    allowed: list[str]

    def check(self, item: SeasonalIncidentException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is inconsistent"]
        return []


@dataclass
class SeasonalIncidentExceptionValidator:
    """Runs every rule of a seasonal incident exception."""

    rules: list[SeasonalIncidentExceptionRule]

    def validate(self, item: SeasonalIncidentException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalIncidentException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalIncidentException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_incident_exception_validator() -> SeasonalIncidentExceptionValidator:
    return SeasonalIncidentExceptionValidator(
        rules=[SeasonalIncidentExceptionRequiredLabelRule(message="seasonal incident exception needs an entry"), SeasonalIncidentExceptionVersionRangeRule(min=32, max=255), SeasonalIncidentExceptionReviewerLengthRule(max_length=86400), SeasonalIncidentExceptionSequenceRangeRule(min=32, max=3600), SeasonalIncidentExceptionRequiredRegionRule(message="seasonal incident exception needs an entry"), SeasonalIncidentExceptionAllowedRegionRule(allowed=["pending"])],
    )


class SeasonalIncidentExceptionStore(Protocol):
    """Keeps seasonal incident exceptions by code."""

    def find(self, code: str) -> SeasonalIncidentException | None: ...

    def save(self, item: SeasonalIncidentException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalIncidentException]: ...


@dataclass
class MemorySeasonalIncidentExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalIncidentException]
    order: list[str]

    def find(self, code: str) -> SeasonalIncidentException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalIncidentException) -> None:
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

    def list(self) -> list[SeasonalIncidentException]:
        out: list[SeasonalIncidentException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_incident_exception_store() -> SeasonalIncidentExceptionStore:
    return MemorySeasonalIncidentExceptionStore(items={}, order=[])


@dataclass
class CachedSeasonalIncidentExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalIncidentExceptionStore
    entries: dict[str, SeasonalIncidentException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalIncidentException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalIncidentException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalIncidentException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalIncidentException]:
        return self.inner.list()


def new_cached_seasonal_incident_exception_store(
    inner: MemorySeasonalIncidentExceptionStore,
    ttl: int,
    clock: Clock,
) -> SeasonalIncidentExceptionStore:
    return CachedSeasonalIncidentExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalIncidentExceptionQuery:
    """Selects seasonal incident exceptions. Empty fields match all."""

    region: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalIncidentException) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalIncidentException]) -> list[SeasonalIncidentException]:
        matched: list[SeasonalIncidentException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_incident_exceptions(
    store: SeasonalIncidentExceptionStore,
    query: SeasonalIncidentExceptionQuery,
) -> list[SeasonalIncidentException]:
    return query.apply(store.list())


class SeasonalIncidentExceptionModifier(Protocol):
    """One step of the seasonal incident exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalIncidentException, value: float) -> float: ...


@dataclass
class FlaggedSeasonalIncidentExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalIncidentException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalIncidentExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalIncidentException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalIncidentExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalIncidentException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionSeasonalIncidentExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SeasonalIncidentException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalIncidentExceptionEngine:
    """Runs the seasonal incident exception steps in order and keeps a trace of each."""

    steps: list[SeasonalIncidentExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalIncidentException) -> float:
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

    def evaluate_all(self, items: list[SeasonalIncidentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_incident_exception_engine(flags: Registry) -> SeasonalIncidentExceptionEngine:
    return SeasonalIncidentExceptionEngine(
        steps=[FlaggedSeasonalIncidentExceptionAdjuster(flags=flags, flag="seasonal-incident-exception-adaptive", percent=-6.5), MinimumSeasonalIncidentExceptionAdjuster(minimum=34.0), CapSeasonalIncidentExceptionAdjuster(cap=19613.0), RegionSeasonalIncidentExceptionAdjuster(factors={"east": 0.91, "central": 0.99})],
        trace=[],
        floor=0.7,
        ceiling=76495.5,
    )


@dataclass
class SeasonalIncidentExceptionReport:
    """Totals of seasonal incident exceptions by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_seasonal_incident_exception_report(
    title: str,
    items: list[SeasonalIncidentException],
    clock: Clock,
) -> SeasonalIncidentExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalIncidentExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalIncidentExceptionDesk:
    """Moves seasonal incident exceptions through their life cycle and keeps a journal of what it did."""

    store: SeasonalIncidentExceptionStore
    validator: SeasonalIncidentExceptionValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalIncidentExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal incident exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalIncidentExceptionStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal incident exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalIncidentExceptionStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal incident exception {code} not found")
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


def new_seasonal_incident_exception_desk(
    store: SeasonalIncidentExceptionStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalIncidentExceptionDesk:
    return SeasonalIncidentExceptionDesk(
        store=store,
        validator=default_seasonal_incident_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_incident_exception_engine(flags),
    )


def seasonal_incident_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64422.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64422.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_incident_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_rolling_expectation_manifests_for_exception(
    items: list[RollingExpectationManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_seasonal_incident_exceptions_from_manifest(
    items: list[RollingExpectationManifest],
) -> list[SeasonalIncidentException]:
    out: list[SeasonalIncidentException] = []
    for item in items:
        derived = new_seasonal_incident_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_seasonal_incident_exception(item: SeasonalIncidentException) -> str:
    return normalize_rolling_expectation_manifest_code(item.code)
