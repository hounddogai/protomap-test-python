"""Regional check run claims: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCheckRunClaimStatus(StrEnum):
    """Where a regional check run claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalCheckRunClaim:
    """One regional check run claim, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    external_ref: str
    locale: str
    starts_at: int
    country: str
    region: str
    weight: float
    approved: bool
    status: RegionalCheckRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCheckRunClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalCheckRunClaimStatus) -> bool:
        match self.status:
            case RegionalCheckRunClaimStatus.OPEN:
                return next_ == RegionalCheckRunClaimStatus.IN_REVIEW or next_ == RegionalCheckRunClaimStatus.RESOLVED
            case RegionalCheckRunClaimStatus.IN_REVIEW:
                match next_:
                    case RegionalCheckRunClaimStatus.RESOLVED | RegionalCheckRunClaimStatus.ARCHIVED:
                        return True
                return False
            case RegionalCheckRunClaimStatus.RESOLVED:
                match next_:
                    case RegionalCheckRunClaimStatus.ARCHIVED:
                        return True
                return False
            case RegionalCheckRunClaimStatus.REOPENED:
                return next_ == RegionalCheckRunClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalCheckRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional check run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.starts_at) + self.weight, 2)

    def copy(self) -> RegionalCheckRunClaim:
        return RegionalCheckRunClaim(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            external_ref=self.external_ref,
            locale=self.locale,
            starts_at=self.starts_at,
            country=self.country,
            region=self.region,
            weight=self.weight,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_check_run_claim(code: str, name: str) -> RegionalCheckRunClaim:
    """Starts a regional check run claim in status open."""
    return RegionalCheckRunClaim(
        code=code,
        name=name,
        freshness_hours=0,
        external_ref="",
        locale="",
        starts_at=0,
        country="",
        region="",
        weight=0.0,
        approved=False,
        status=RegionalCheckRunClaimStatus.OPEN,
    )


class RegionalCheckRunClaimRule(Protocol):
    """A rule a regional check run claim must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCheckRunClaim) -> list[str]: ...


@dataclass
class RegionalCheckRunClaimRequiredCodeRule:
    message: str

    def check(self, item: RegionalCheckRunClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunClaimStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCheckRunClaim) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RegionalCheckRunClaimFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCheckRunClaim) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCheckRunClaimValidator:
    """Runs every rule of a regional check run claim."""

    rules: list[RegionalCheckRunClaimRule]

    def validate(self, item: RegionalCheckRunClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCheckRunClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCheckRunClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_check_run_claim_validator() -> RegionalCheckRunClaimValidator:
    return RegionalCheckRunClaimValidator(
        rules=[RegionalCheckRunClaimRequiredCodeRule(message="regional check run claim needs this field"), RegionalCheckRunClaimStartsAtRangeRule(min=3600, max=3600), RegionalCheckRunClaimFreshnessHoursRangeRule(min=120, max=3600)],
    )


class RegionalCheckRunClaimStore(Protocol):
    """Keeps regional check run claims by code."""

    def find(self, code: str) -> RegionalCheckRunClaim | None: ...

    def save(self, item: RegionalCheckRunClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCheckRunClaim]: ...


@dataclass
class MemoryRegionalCheckRunClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCheckRunClaim]
    order: list[str]

    def find(self, code: str) -> RegionalCheckRunClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCheckRunClaim) -> None:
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

    def list(self) -> list[RegionalCheckRunClaim]:
        out: list[RegionalCheckRunClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_check_run_claim_store() -> RegionalCheckRunClaimStore:
    return MemoryRegionalCheckRunClaimStore(items={}, order=[])


@dataclass
class CachedRegionalCheckRunClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCheckRunClaimStore
    entries: dict[str, RegionalCheckRunClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCheckRunClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCheckRunClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCheckRunClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCheckRunClaim]:
        return self.inner.list()


def new_cached_regional_check_run_claim_store(
    inner: MemoryRegionalCheckRunClaimStore,
    ttl: int,
    clock: Clock,
) -> RegionalCheckRunClaimStore:
    return CachedRegionalCheckRunClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCheckRunClaimQuery:
    """Selects regional check run claims. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCheckRunClaim) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCheckRunClaim]) -> list[RegionalCheckRunClaim]:
        matched: list[RegionalCheckRunClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_check_run_claims(
    store: RegionalCheckRunClaimStore,
    query: RegionalCheckRunClaimQuery,
) -> list[RegionalCheckRunClaim]:
    return query.apply(store.list())


class RegionalCheckRunClaimStep(Protocol):
    """One step of the regional check run claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCheckRunClaim, value: float) -> float: ...


@dataclass
class MinimumRegionalCheckRunClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCheckRunClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalCheckRunClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCheckRunClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalCheckRunClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCheckRunClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalCheckRunClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCheckRunClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalCheckRunClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCheckRunClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCheckRunClaimEngine:
    """Runs the regional check run claim steps in order and keeps a trace of each."""

    steps: list[RegionalCheckRunClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalCheckRunClaim) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[RegionalCheckRunClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_check_run_claim_engine() -> RegionalCheckRunClaimEngine:
    return RegionalCheckRunClaimEngine(
        steps=[MinimumRegionalCheckRunClaimAdjuster(minimum=25.5), CapRegionalCheckRunClaimAdjuster(cap=15512.0), TieredRegionalCheckRunClaimAdjuster(bounds=[1602.0, 6824.0], rates=[1.08, 0.94]), RoundingRegionalCheckRunClaimAdjuster(step=0.5), PercentRegionalCheckRunClaimAdjuster(percent=-17.0)],
        trace=[],
        floor=0.5,
        ceiling=6538.0,
    )


@dataclass
class RegionalCheckRunClaimReport:
    """Totals of regional check run claims by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_regional_check_run_claim_report(
    title: str,
    items: list[RegionalCheckRunClaim],
    clock: Clock,
) -> RegionalCheckRunClaimReport:
    groups: dict[str, list[RegionalCheckRunClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCheckRunClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return RegionalCheckRunClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalCheckRunClaimManager:
    """Moves regional check run claims through their life cycle and keeps a journal of what it did."""

    store: RegionalCheckRunClaimStore
    validator: RegionalCheckRunClaimValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCheckRunClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional check run claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCheckRunClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional check run claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCheckRunClaimStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional check run claim {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_check_run_claim_manager(
    store: RegionalCheckRunClaimStore,
    clock: Clock,
) -> RegionalCheckRunClaimManager:
    return RegionalCheckRunClaimManager(
        store=store,
        validator=default_regional_check_run_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_check_run_claim_engine(),
    )


def classify_regional_check_run_claim(score: float) -> str:
    """Names the band a regional check run claim score falls in."""
    if score < 15.4:
        return "medium"
    if score < 24.6:
        return "ok"
    return "minimal"


def normalize_regional_check_run_claim_code(code: str) -> str:
    """Puts a regional check run claim code in its canonical RCRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRC-"):
        return clean
    return f"RCRC-{clean.replace(' ', '-')}"


def regional_check_run_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80268.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80268.0:
            break
        spent += amount
        accepted += 1
    return accepted
