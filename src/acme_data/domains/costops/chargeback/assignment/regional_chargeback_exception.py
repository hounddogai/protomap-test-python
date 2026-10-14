"""Regional chargeback exceptions: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalChargebackExceptionStatus(StrEnum):
    """Where a regional chargeback exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalChargebackException:
    """A regional chargeback exception. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    weight: float
    owner_team: str
    starts_at: int
    version: int
    status: RegionalChargebackExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalChargebackExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalChargebackExceptionStatus) -> bool:
        match self.status:
            case RegionalChargebackExceptionStatus.NEW:
                match next_:
                    case RegionalChargebackExceptionStatus.QUEUED | RegionalChargebackExceptionStatus.RUNNING:
                        return True
                return False
            case RegionalChargebackExceptionStatus.QUEUED:
                return next_ == RegionalChargebackExceptionStatus.FAILED
            case RegionalChargebackExceptionStatus.RUNNING:
                return next_ == RegionalChargebackExceptionStatus.DONE
            case RegionalChargebackExceptionStatus.DONE:
                return next_ == RegionalChargebackExceptionStatus.FAILED
        return False

    def move_to(self, next_: RegionalChargebackExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional chargeback exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(float(self.version) * float(self.starts_at), 2)

    def copy(self) -> RegionalChargebackException:
        return RegionalChargebackException(
            code=self.code,
            label=self.label,
            summary=self.summary,
            weight=self.weight,
            owner_team=self.owner_team,
            starts_at=self.starts_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_chargeback_exception(code: str, label: str) -> RegionalChargebackException:
    """Starts a regional chargeback exception in status new."""
    return RegionalChargebackException(
        code=code,
        label=label,
        summary="",
        weight=0.0,
        owner_team="",
        starts_at=0,
        version=0,
        status=RegionalChargebackExceptionStatus.NEW,
    )


class RegionalChargebackExceptionRule(Protocol):
    """A rule a regional chargeback exception must pass. Check returns its problems, or none."""

    def check(self, item: RegionalChargebackException) -> list[str]: ...


@dataclass
class RegionalChargebackExceptionRequiredCodeRule:
    message: str

    def check(self, item: RegionalChargebackException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackExceptionStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalChargebackException) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RegionalChargebackExceptionRequiredSummaryRule:
    message: str

    def check(self, item: RegionalChargebackException) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackExceptionOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RegionalChargebackException) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalChargebackExceptionValidator:
    """Runs every rule of a regional chargeback exception."""

    rules: list[RegionalChargebackExceptionRule]

    def validate(self, item: RegionalChargebackException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalChargebackException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalChargebackException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_chargeback_exception_validator() -> RegionalChargebackExceptionValidator:
    return RegionalChargebackExceptionValidator(
        rules=[RegionalChargebackExceptionRequiredCodeRule(message="regional chargeback exception needs this field"), RegionalChargebackExceptionStartsAtRangeRule(min=64, max=80), RegionalChargebackExceptionRequiredSummaryRule(message="regional chargeback exception needs an entry"), RegionalChargebackExceptionOwnerTeamLengthRule(max_length=16)],
    )


class RegionalChargebackExceptionStore(Protocol):
    """Keeps regional chargeback exceptions by code."""

    def find(self, code: str) -> RegionalChargebackException | None: ...

    def save(self, item: RegionalChargebackException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalChargebackException]: ...


@dataclass
class MemoryRegionalChargebackExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalChargebackException]
    order: list[str]

    def find(self, code: str) -> RegionalChargebackException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalChargebackException) -> None:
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

    def list(self) -> list[RegionalChargebackException]:
        out: list[RegionalChargebackException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_chargeback_exception_store() -> RegionalChargebackExceptionStore:
    return MemoryRegionalChargebackExceptionStore(items={}, order=[])


@dataclass
class CachedRegionalChargebackExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalChargebackExceptionStore
    entries: dict[str, RegionalChargebackException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalChargebackException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalChargebackException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalChargebackException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalChargebackException]:
        return self.inner.list()


def new_cached_regional_chargeback_exception_store(
    inner: MemoryRegionalChargebackExceptionStore,
    ttl: int,
    clock: Clock,
) -> RegionalChargebackExceptionStore:
    return CachedRegionalChargebackExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalChargebackExceptionQuery:
    """Selects regional chargeback exceptions. Empty fields match all."""

    owner_team: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalChargebackException) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalChargebackException]) -> list[RegionalChargebackException]:
        matched: list[RegionalChargebackException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_chargeback_exceptions(
    store: RegionalChargebackExceptionStore,
    query: RegionalChargebackExceptionQuery,
) -> list[RegionalChargebackException]:
    return query.apply(store.list())


class RegionalChargebackExceptionStep(Protocol):
    """One step of the regional chargeback exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalChargebackException, value: float) -> float: ...


@dataclass
class CapRegionalChargebackExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalChargebackException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalChargebackExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalChargebackException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalChargebackExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalChargebackException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalChargebackExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalChargebackException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamRegionalChargebackExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RegionalChargebackException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalChargebackExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalChargebackException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalChargebackExceptionEngine:
    """Runs the regional chargeback exception steps in order and keeps a trace of each."""

    steps: list[RegionalChargebackExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalChargebackException) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalChargebackException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_chargeback_exception_engine(flags: Registry) -> RegionalChargebackExceptionEngine:
    return RegionalChargebackExceptionEngine(
        steps=[CapRegionalChargebackExceptionAdjuster(cap=9162.0), TieredRegionalChargebackExceptionAdjuster(bounds=[256.0, 4424.0, 8474.0], rates=[0.84, 1.12, 1.13]), RoundingRegionalChargebackExceptionAdjuster(step=1.0), PercentRegionalChargebackExceptionAdjuster(percent=-0.2), OwnerTeamRegionalChargebackExceptionAdjuster(factors={"online": 1.22, "retail": 1.34, "north": 1.26}), FlaggedRegionalChargebackExceptionAdjuster(flags=flags, flag="regional-chargeback-exception-primary", percent=3.0)],
        trace=[],
        floor=2.4,
        ceiling=1258.9,
    )


@dataclass
class RegionalChargebackExceptionView:
    """How screens and exports show a regional chargeback exception."""

    code_text: str
    label: str
    summary: str
    weight_text: str
    owner_team_text: str
    starts_at_text: str
    version_text: str
    status_label: str


def to_regional_chargeback_exception_view(item: RegionalChargebackException) -> RegionalChargebackExceptionView:
    return RegionalChargebackExceptionView(
        code_text=truncate(item.code, 80),
        label=item.label,
        summary=item.summary,
        weight_text=format(item.weight, ".2f"),
        owner_team_text=item.owner_team,
        starts_at_text=str(item.starts_at),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_regional_chargeback_exception_views(
    items: list[RegionalChargebackException],
) -> list[RegionalChargebackExceptionView]:
    views: list[RegionalChargebackExceptionView] = []
    for item in items:
        views.append(to_regional_chargeback_exception_view(item))
    return views


def sum_regional_chargeback_exception_view(view: RegionalChargebackExceptionView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_starts_at = int(view.starts_at_text)
    parsed_version = int(view.version_text)
    return parsed_weight + float(parsed_starts_at) + float(parsed_version)


@dataclass
class RegionalChargebackExceptionReport:
    """Totals of regional chargeback exceptions by owner team."""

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


def build_regional_chargeback_exception_report(
    title: str,
    items: list[RegionalChargebackException],
    clock: Clock,
) -> RegionalChargebackExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalChargebackExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_chargeback_exception_code(code: str) -> str:
    """Puts a regional chargeback exception code in its canonical RCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCE-"):
        return clean
    return f"RCE-{clean.replace(' ', '-')}"


def regional_chargeback_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
