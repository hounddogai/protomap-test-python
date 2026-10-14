"""Manual quarantine claims: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_target.adaptive_check_run_claim import (
    normalize_adaptive_check_run_claim_code,
)
from acme_data.domains.quality.check_run.run_target.check_run_forecast import CheckRunForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualQuarantineClaimStatus(StrEnum):
    """Where a manual quarantine claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualQuarantineClaim:
    """A manual quarantine claim as the quarantine team keeps it."""

    code: str
    title: str
    freshness_hours: int
    priority: int
    updated_at: int
    ends_at: int
    region: str
    null_ratio: float
    feature_name: str
    status: ManualQuarantineClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQuarantineClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualQuarantineClaimStatus) -> bool:
        match self.status:
            case ManualQuarantineClaimStatus.PLANNED:
                return next_ == ManualQuarantineClaimStatus.SCHEDULED
            case ManualQuarantineClaimStatus.SCHEDULED:
                match next_:
                    case ManualQuarantineClaimStatus.COMPLETED:
                        return True
                return False
            case ManualQuarantineClaimStatus.IN_PROGRESS:
                match next_:
                    case ManualQuarantineClaimStatus.COMPLETED:
                        return True
                return False
            case ManualQuarantineClaimStatus.COMPLETED:
                return next_ == ManualQuarantineClaimStatus.CANCELLED
        return False

    def move_to(self, next_: ManualQuarantineClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual quarantine claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'manual quarantine claim'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.ends_at) - float(self.updated_at), 2)

    def copy(self) -> ManualQuarantineClaim:
        return ManualQuarantineClaim(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            region=self.region,
            null_ratio=self.null_ratio,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_quarantine_claim(code: str, title: str) -> ManualQuarantineClaim:
    """Starts a manual quarantine claim in status planned."""
    return ManualQuarantineClaim(
        code=code,
        title=title,
        freshness_hours=0,
        priority=0,
        updated_at=0,
        ends_at=0,
        region="",
        null_ratio=0.0,
        feature_name="",
        status=ManualQuarantineClaimStatus.PLANNED,
    )


class ManualQuarantineClaimRule(Protocol):
    """A rule a manual quarantine claim must pass. Check returns its problems, or none."""

    def check(self, item: ManualQuarantineClaim) -> list[str]: ...


@dataclass
class ManualQuarantineClaimUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualQuarantineClaim) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ManualQuarantineClaimPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ManualQuarantineClaim) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualQuarantineClaimTitleLengthRule:
    max_length: int

    def check(self, item: ManualQuarantineClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQuarantineClaimRequiredRegionRule:
    message: str

    def check(self, item: ManualQuarantineClaim) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantineClaimValidator:
    """Runs every rule of a manual quarantine claim."""

    rules: list[ManualQuarantineClaimRule]

    def validate(self, item: ManualQuarantineClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualQuarantineClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQuarantineClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_quarantine_claim_validator() -> ManualQuarantineClaimValidator:
    return ManualQuarantineClaimValidator(
        rules=[ManualQuarantineClaimUpdatedAtRangeRule(min=64, max=3600), ManualQuarantineClaimPriorityRangeRule(min=32, max=120), ManualQuarantineClaimTitleLengthRule(max_length=86400), ManualQuarantineClaimRequiredRegionRule(message="manual quarantine claim needs this field")],
    )


class ManualQuarantineClaimStore(Protocol):
    """Keeps manual quarantine claims by code."""

    def find(self, code: str) -> ManualQuarantineClaim | None: ...

    def save(self, item: ManualQuarantineClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQuarantineClaim]: ...


@dataclass
class MemoryManualQuarantineClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQuarantineClaim]
    order: list[str]

    def find(self, code: str) -> ManualQuarantineClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQuarantineClaim) -> None:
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

    def list(self) -> list[ManualQuarantineClaim]:
        out: list[ManualQuarantineClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_quarantine_claim_store() -> ManualQuarantineClaimStore:
    return MemoryManualQuarantineClaimStore(items={}, order=[])


@dataclass
class CachedManualQuarantineClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQuarantineClaimStore
    entries: dict[str, ManualQuarantineClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQuarantineClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQuarantineClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQuarantineClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQuarantineClaim]:
        return self.inner.list()


def new_cached_manual_quarantine_claim_store(
    inner: MemoryManualQuarantineClaimStore,
    ttl: int,
    clock: Clock,
) -> ManualQuarantineClaimStore:
    return CachedManualQuarantineClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQuarantineClaimQuery:
    """Selects manual quarantine claims. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQuarantineClaim) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQuarantineClaim]) -> list[ManualQuarantineClaim]:
        matched: list[ManualQuarantineClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_quarantine_claims(
    store: ManualQuarantineClaimStore,
    query: ManualQuarantineClaimQuery,
) -> list[ManualQuarantineClaim]:
    return query.apply(store.list())


class ManualQuarantineClaimModifier(Protocol):
    """One step of the manual quarantine claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQuarantineClaim, value: float) -> float: ...


@dataclass
class PercentManualQuarantineClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualQuarantineClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionManualQuarantineClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ManualQuarantineClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualQuarantineClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualQuarantineClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualQuarantineClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualQuarantineClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualQuarantineClaimEngine:
    """Runs the manual quarantine claim steps in order and keeps a trace of each."""

    steps: list[ManualQuarantineClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualQuarantineClaim) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualQuarantineClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_quarantine_claim_engine() -> ManualQuarantineClaimEngine:
    return ManualQuarantineClaimEngine(
        steps=[PercentManualQuarantineClaimAdjuster(percent=15.2), RegionManualQuarantineClaimAdjuster(factors={"online": 0.82}), MinimumManualQuarantineClaimAdjuster(minimum=34.3), RoundingManualQuarantineClaimAdjuster(step=5.0)],
        trace=[],
        floor=0.1,
        ceiling=56072.6,
    )


@dataclass
class ManualQuarantineClaimView:
    """How screens and exports show a manual quarantine claim."""

    code_text: str
    title: str
    freshness_hours: str
    priority: str
    updated_at: str
    ends_at_text: str
    region: str
    null_ratio: str
    feature_name: str
    status_label: str


def to_manual_quarantine_claim_view(item: ManualQuarantineClaim) -> ManualQuarantineClaimView:
    return ManualQuarantineClaimView(
        code_text=truncate(item.code, 64),
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        priority=str(item.priority),
        updated_at=str(item.updated_at),
        ends_at_text=str(item.ends_at),
        region=item.region,
        null_ratio=format(item.null_ratio, ".2f"),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_manual_quarantine_claim_views(items: list[ManualQuarantineClaim]) -> list[ManualQuarantineClaimView]:
    views: list[ManualQuarantineClaimView] = []
    for item in items:
        views.append(to_manual_quarantine_claim_view(item))
    return views


def sum_manual_quarantine_claim_view(view: ManualQuarantineClaimView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_priority = int(view.priority)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_freshness_hours) + float(parsed_priority) + float(parsed_updated_at)


@dataclass
class ManualQuarantineClaimReport:
    """Totals of manual quarantine claims by region."""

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


def build_manual_quarantine_claim_report(
    title: str,
    items: list[ManualQuarantineClaim],
    clock: Clock,
) -> ManualQuarantineClaimReport:
    groups: dict[str, list[ManualQuarantineClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualQuarantineClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return ManualQuarantineClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualQuarantineClaimCoordinator:
    """Moves manual quarantine claims through their life cycle and keeps a journal of what it did."""

    store: ManualQuarantineClaimStore
    validator: ManualQuarantineClaimValidator
    clock: Clock
    journal: list[str]
    engine: ManualQuarantineClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual quarantine claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualQuarantineClaimStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual quarantine claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualQuarantineClaimStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual quarantine claim {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_quarantine_claim_coordinator(
    store: ManualQuarantineClaimStore,
    clock: Clock,
) -> ManualQuarantineClaimCoordinator:
    return ManualQuarantineClaimCoordinator(
        store=store,
        validator=default_manual_quarantine_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_quarantine_claim_engine(),
    )


def classify_manual_quarantine_claim(score: float) -> str:
    """Names the band a manual quarantine claim score falls in."""
    if score < 19.7:
        return "elevated"
    if score < 52.9:
        return "medium"
    if score < 88.5:
        return "critical"
    return "ok"


def manual_quarantine_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_manual_quarantine_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_quarantine_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58913.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58913.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_check_run_forecasts_for_claim(items: list[CheckRunForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_manual_quarantine_claims_from_forecast(items: list[CheckRunForecast]) -> list[ManualQuarantineClaim]:
    out: list[ManualQuarantineClaim] = []
    for item in items:
        derived = new_manual_quarantine_claim(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_manual_quarantine_claim(item: ManualQuarantineClaim) -> str:
    return normalize_adaptive_check_run_claim_code(item.code)
