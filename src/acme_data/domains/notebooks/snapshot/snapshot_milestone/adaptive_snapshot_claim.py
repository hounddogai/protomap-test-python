"""Adaptive snapshot claims: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.variance.default_export_proposal import DefaultExportProposal
from acme_data.domains.notebooks.export_item.variance.manual_export_variance import (
    normalize_manual_export_variance_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveSnapshotClaimStatus(StrEnum):
    """Where a adaptive snapshot claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveSnapshotClaim:
    """The record of a adaptive snapshot claim and its current status."""

    code: str
    name: str
    phone: str
    ceiling: float
    region: str
    window_days: int
    maximum: float
    contact_email: str
    floor_value: float
    retries: int
    timezone: str
    status: AdaptiveSnapshotClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSnapshotClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSnapshotClaimStatus) -> bool:
        match self.status:
            case AdaptiveSnapshotClaimStatus.PROPOSED:
                match next_:
                    case AdaptiveSnapshotClaimStatus.APPROVED:
                        return True
                return False
            case AdaptiveSnapshotClaimStatus.APPROVED:
                return next_ == AdaptiveSnapshotClaimStatus.WITHDRAWN
            case AdaptiveSnapshotClaimStatus.REJECTED:
                return next_ == AdaptiveSnapshotClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveSnapshotClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive snapshot claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.retries) - self.floor_value, 2)

    def copy(self) -> AdaptiveSnapshotClaim:
        return AdaptiveSnapshotClaim(
            code=self.code,
            name=self.name,
            phone=self.phone,
            ceiling=self.ceiling,
            region=self.region,
            window_days=self.window_days,
            maximum=self.maximum,
            contact_email=self.contact_email,
            floor_value=self.floor_value,
            retries=self.retries,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_snapshot_claim(code: str, name: str) -> AdaptiveSnapshotClaim:
    """Starts a adaptive snapshot claim in status proposed."""
    return AdaptiveSnapshotClaim(
        code=code,
        name=name,
        phone="",
        ceiling=0.0,
        region="",
        window_days=0,
        maximum=0.0,
        contact_email="",
        floor_value=0.0,
        retries=0,
        timezone="",
        status=AdaptiveSnapshotClaimStatus.PROPOSED,
    )


class AdaptiveSnapshotClaimRule(Protocol):
    """A rule a adaptive snapshot claim must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSnapshotClaim) -> list[str]: ...


@dataclass
class AdaptiveSnapshotClaimWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSnapshotClaim) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSnapshotClaimRequiredNameRule:
    message: str

    def check(self, item: AdaptiveSnapshotClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSnapshotClaimFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSnapshotClaim) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSnapshotClaimRequiredPhoneRule:
    message: str

    def check(self, item: AdaptiveSnapshotClaim) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSnapshotClaimNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveSnapshotClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSnapshotClaimValidator:
    """Runs every rule of a adaptive snapshot claim."""

    rules: list[AdaptiveSnapshotClaimRule]

    def validate(self, item: AdaptiveSnapshotClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSnapshotClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSnapshotClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_snapshot_claim_validator() -> AdaptiveSnapshotClaimValidator:
    return AdaptiveSnapshotClaimValidator(
        rules=[AdaptiveSnapshotClaimWindowDaysRangeRule(min=3600, max=86400), AdaptiveSnapshotClaimRequiredNameRule(message="adaptive snapshot claim needs this field"), AdaptiveSnapshotClaimFloorValueRangeRule(min=9.9, max=3959.8), AdaptiveSnapshotClaimRequiredPhoneRule(message="adaptive snapshot claim needs an entry"), AdaptiveSnapshotClaimNameLengthRule(max_length=16)],
    )


class AdaptiveSnapshotClaimStore(Protocol):
    """Keeps adaptive snapshot claims by code."""

    def find(self, code: str) -> AdaptiveSnapshotClaim | None: ...

    def save(self, item: AdaptiveSnapshotClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSnapshotClaim]: ...


@dataclass
class MemoryAdaptiveSnapshotClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSnapshotClaim]
    order: list[str]

    def find(self, code: str) -> AdaptiveSnapshotClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSnapshotClaim) -> None:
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

    def list(self) -> list[AdaptiveSnapshotClaim]:
        out: list[AdaptiveSnapshotClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_snapshot_claim_store() -> AdaptiveSnapshotClaimStore:
    return MemoryAdaptiveSnapshotClaimStore(items={}, order=[])


@dataclass
class CachedAdaptiveSnapshotClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSnapshotClaimStore
    entries: dict[str, AdaptiveSnapshotClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSnapshotClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSnapshotClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSnapshotClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSnapshotClaim]:
        return self.inner.list()


def new_cached_adaptive_snapshot_claim_store(
    inner: MemoryAdaptiveSnapshotClaimStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSnapshotClaimStore:
    return CachedAdaptiveSnapshotClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSnapshotClaimQuery:
    """Selects adaptive snapshot claims. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSnapshotClaim) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSnapshotClaim]) -> list[AdaptiveSnapshotClaim]:
        matched: list[AdaptiveSnapshotClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_snapshot_claims(
    store: AdaptiveSnapshotClaimStore,
    query: AdaptiveSnapshotClaimQuery,
) -> list[AdaptiveSnapshotClaim]:
    return query.apply(store.list())


class AdaptiveSnapshotClaimStep(Protocol):
    """One step of the adaptive snapshot claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSnapshotClaim, value: float) -> float: ...


@dataclass
class RoundingAdaptiveSnapshotClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveSnapshotClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveSnapshotClaimRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: AdaptiveSnapshotClaim, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class CapAdaptiveSnapshotClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveSnapshotClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveSnapshotClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveSnapshotClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveSnapshotClaimEngine:
    """Runs the adaptive snapshot claim steps in order and keeps a trace of each."""

    steps: list[AdaptiveSnapshotClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveSnapshotClaim) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveSnapshotClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_snapshot_claim_engine() -> AdaptiveSnapshotClaimEngine:
    return AdaptiveSnapshotClaimEngine(
        steps=[RoundingAdaptiveSnapshotClaimAdjuster(step=0.05), AdaptiveSnapshotClaimRetriesOffsetAdjuster(weight=0.4), CapAdaptiveSnapshotClaimAdjuster(cap=43775.0), TieredAdaptiveSnapshotClaimAdjuster(bounds=[2285.0, 8738.0], rates=[1.04, 1.2])],
        trace=[],
        floor=1.4,
        ceiling=61123.4,
    )


@dataclass
class AdaptiveSnapshotClaimReport:
    """Totals of adaptive snapshot claims by region."""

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


def build_adaptive_snapshot_claim_report(
    title: str,
    items: list[AdaptiveSnapshotClaim],
    clock: Clock,
) -> AdaptiveSnapshotClaimReport:
    groups: dict[str, list[AdaptiveSnapshotClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveSnapshotClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return AdaptiveSnapshotClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveSnapshotClaimWorkflow:
    """Moves adaptive snapshot claims through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSnapshotClaimStore
    validator: AdaptiveSnapshotClaimValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveSnapshotClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSnapshotClaimStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSnapshotClaimStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive snapshot claim {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_adaptive_snapshot_claim_workflow(
    store: AdaptiveSnapshotClaimStore,
    clock: Clock,
) -> AdaptiveSnapshotClaimWorkflow:
    return AdaptiveSnapshotClaimWorkflow(
        store=store,
        validator=default_adaptive_snapshot_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_snapshot_claim_engine(),
    )


def classify_adaptive_snapshot_claim(score: float) -> str:
    """Names the band a adaptive snapshot claim score falls in."""
    if score < 49.1:
        return "high"
    if score < 53.5:
        return "watch"
    return "minimal"


def adaptive_snapshot_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16951.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16951.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_adaptive_snapshot_claim_code(code: str) -> str:
    """Puts a adaptive snapshot claim code in its canonical ASC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASC-"):
        return clean
    return f"ASC-{clean.replace(' ', '-')}"


def adaptive_snapshot_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_default_export_proposals_for_claim(items: list[DefaultExportProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_snapshot_claims_from_proposal(
    items: list[DefaultExportProposal],
) -> list[AdaptiveSnapshotClaim]:
    out: list[AdaptiveSnapshotClaim] = []
    for item in items:
        derived = new_adaptive_snapshot_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_adaptive_snapshot_claim(item: AdaptiveSnapshotClaim) -> str:
    return normalize_manual_export_variance_code(item.code)
