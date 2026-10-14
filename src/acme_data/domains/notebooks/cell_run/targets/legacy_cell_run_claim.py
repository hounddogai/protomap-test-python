"""Legacy cell run claims: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.snapshot_estimate.scheduled_snapshot_slot import (
    scheduled_snapshot_slot_bucket,
)
from acme_data.domains.notebooks.snapshot.snapshot_estimate.strict_snapshot_estimate import StrictSnapshotEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyCellRunClaimStatus(StrEnum):
    """Where a legacy cell run claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyCellRunClaim:
    """A legacy cell run claim as the cell run team keeps it."""

    code: str
    label: str
    owner_id: str
    country: str
    column: str
    retries: int
    batch_size: int
    status: LegacyCellRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCellRunClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyCellRunClaimStatus) -> bool:
        match self.status:
            case LegacyCellRunClaimStatus.IDLE:
                match next_:
                    case LegacyCellRunClaimStatus.READY:
                        return True
                return False
            case LegacyCellRunClaimStatus.WARMING:
                return next_ == LegacyCellRunClaimStatus.READY
            case LegacyCellRunClaimStatus.READY:
                return next_ == LegacyCellRunClaimStatus.DRAINING
            case LegacyCellRunClaimStatus.DRAINING:
                return next_ == LegacyCellRunClaimStatus.STOPPED
        return False

    def move_to(self, next_: LegacyCellRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cell run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.retries) * float(self.batch_size), 2)

    def copy(self) -> LegacyCellRunClaim:
        return LegacyCellRunClaim(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            country=self.country,
            column=self.column,
            retries=self.retries,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_cell_run_claim(code: str, label: str) -> LegacyCellRunClaim:
    """Starts a legacy cell run claim in status idle."""
    return LegacyCellRunClaim(
        code=code,
        label=label,
        owner_id="",
        country="",
        column="",
        retries=0,
        batch_size=0,
        status=LegacyCellRunClaimStatus.IDLE,
    )


class LegacyCellRunClaimRule(Protocol):
    """A rule a legacy cell run claim must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCellRunClaim) -> list[str]: ...


@dataclass
class LegacyCellRunClaimCountryLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunClaim) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunClaimRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCellRunClaim) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class LegacyCellRunClaimRequiredOwnerIdRule:
    message: str

    def check(self, item: LegacyCellRunClaim) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCellRunClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyCellRunClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class LegacyCellRunClaimValidator:
    """Runs every rule of a legacy cell run claim."""

    rules: list[LegacyCellRunClaimRule]

    def validate(self, item: LegacyCellRunClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCellRunClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCellRunClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cell_run_claim_validator() -> LegacyCellRunClaimValidator:
    return LegacyCellRunClaimValidator(
        rules=[LegacyCellRunClaimCountryLengthRule(max_length=16), LegacyCellRunClaimRetriesRangeRule(min=1000, max=86400), LegacyCellRunClaimRequiredOwnerIdRule(message="legacy cell run claim needs an entry"), LegacyCellRunClaimAllowedCodeRule(allowed=[])],
    )


class LegacyCellRunClaimStore(Protocol):
    """Keeps legacy cell run claims by code."""

    def find(self, code: str) -> LegacyCellRunClaim | None: ...

    def save(self, item: LegacyCellRunClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCellRunClaim]: ...


@dataclass
class MemoryLegacyCellRunClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCellRunClaim]
    order: list[str]

    def find(self, code: str) -> LegacyCellRunClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCellRunClaim) -> None:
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

    def list(self) -> list[LegacyCellRunClaim]:
        out: list[LegacyCellRunClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cell_run_claim_store() -> LegacyCellRunClaimStore:
    return MemoryLegacyCellRunClaimStore(items={}, order=[])


@dataclass
class CachedLegacyCellRunClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCellRunClaimStore
    entries: dict[str, LegacyCellRunClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCellRunClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCellRunClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCellRunClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCellRunClaim]:
        return self.inner.list()


def new_cached_legacy_cell_run_claim_store(
    inner: MemoryLegacyCellRunClaimStore,
    ttl: int,
    clock: Clock,
) -> LegacyCellRunClaimStore:
    return CachedLegacyCellRunClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCellRunClaimQuery:
    """Selects legacy cell run claims. Empty fields match all."""

    country: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCellRunClaim) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCellRunClaim]) -> list[LegacyCellRunClaim]:
        matched: list[LegacyCellRunClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cell_run_claims(
    store: LegacyCellRunClaimStore,
    query: LegacyCellRunClaimQuery,
) -> list[LegacyCellRunClaim]:
    return query.apply(store.list())


class LegacyCellRunClaimAdjuster(Protocol):
    """One step of the legacy cell run claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCellRunClaim, value: float) -> float: ...


@dataclass
class RoundingLegacyCellRunClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCellRunClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyCellRunClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyCellRunClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyCellRunClaimBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: LegacyCellRunClaim, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentLegacyCellRunClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCellRunClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacyCellRunClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyCellRunClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyCellRunClaimEngine:
    """Runs the legacy cell run claim steps in order and keeps a trace of each."""

    steps: list[LegacyCellRunClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyCellRunClaim) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[LegacyCellRunClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_cell_run_claim_engine(flags: Registry) -> LegacyCellRunClaimEngine:
    return LegacyCellRunClaimEngine(
        steps=[RoundingLegacyCellRunClaimAdjuster(step=0.05), TieredLegacyCellRunClaimAdjuster(bounds=[22.0, 4113.0, 5546.0], rates=[0.92, 0.93, 0.97]), LegacyCellRunClaimBatchSizeOffsetAdjuster(weight=0.33), PercentLegacyCellRunClaimAdjuster(percent=23.7), FlaggedLegacyCellRunClaimAdjuster(flags=flags, flag="legacy-cell-run-claim-seasonal", percent=7.7)],
        trace=[],
        floor=3.1,
        ceiling=21152.9,
    )


@dataclass
class LegacyCellRunClaimView:
    """How screens and exports show a legacy cell run claim."""

    code: str
    label: str
    owner_id: str
    country_text: str
    column: str
    retries: str
    batch_size: str
    status_label: str


def to_legacy_cell_run_claim_view(item: LegacyCellRunClaim) -> LegacyCellRunClaimView:
    return LegacyCellRunClaimView(
        code=truncate(item.code, 120),
        label=item.label,
        owner_id=item.owner_id,
        country_text=item.country,
        column=item.column,
        retries=str(item.retries),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cell_run_claim_views(items: list[LegacyCellRunClaim]) -> list[LegacyCellRunClaimView]:
    views: list[LegacyCellRunClaimView] = []
    for item in items:
        views.append(to_legacy_cell_run_claim_view(item))
    return views


def sum_legacy_cell_run_claim_view(view: LegacyCellRunClaimView) -> float:
    parsed_retries = int(view.retries)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_retries) + float(parsed_batch_size)


@dataclass
class LegacyCellRunClaimReport:
    """Totals of legacy cell run claims by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_legacy_cell_run_claim_report(
    title: str,
    items: list[LegacyCellRunClaim],
    clock: Clock,
) -> LegacyCellRunClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyCellRunClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyCellRunClaimWorkflow:
    """Moves legacy cell run claims through their life cycle and keeps a journal of what it did."""

    store: LegacyCellRunClaimStore
    validator: LegacyCellRunClaimValidator
    clock: Clock
    journal: list[str]
    engine: LegacyCellRunClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cell run claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCellRunClaimStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cell run claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCellRunClaimStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cell run claim {code} not found")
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


def new_legacy_cell_run_claim_workflow(
    store: LegacyCellRunClaimStore,
    clock: Clock,
    flags: Registry,
) -> LegacyCellRunClaimWorkflow:
    return LegacyCellRunClaimWorkflow(
        store=store,
        validator=default_legacy_cell_run_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_cell_run_claim_engine(flags),
    )


def legacy_cell_run_claim_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_legacy_cell_run_claim(score: float) -> str:
    """Names the band a legacy cell run claim score falls in."""
    if score < 37.3:
        return "low"
    if score < 62.5:
        return "high"
    if score < 81.7:
        return "elevated"
    return "watch"


def legacy_cell_run_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96140.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96140.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_snapshot_estimates_for_claim(items: list[StrictSnapshotEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_legacy_cell_run_claims_from_estimate(items: list[StrictSnapshotEstimate]) -> list[LegacyCellRunClaim]:
    out: list[LegacyCellRunClaim] = []
    for item in items:
        derived = new_legacy_cell_run_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_legacy_cell_run_claim(item: LegacyCellRunClaim) -> str:
    return scheduled_snapshot_slot_bucket(item.effective_total())
