"""Manual deployment claims: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualDeploymentClaimStatus(StrEnum):
    """Where a manual deployment claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualDeploymentClaim:
    """A manual deployment claim as the deployment team keeps it."""

    code: str
    title: str
    name: str
    unit: str
    summary: str
    revision: int
    feature_name: str
    label: str
    schema_version: int
    model_id: str
    updated_at: int
    status: ManualDeploymentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeploymentClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualDeploymentClaimStatus) -> bool:
        match self.status:
            case ManualDeploymentClaimStatus.REQUESTED:
                match next_:
                    case ManualDeploymentClaimStatus.GRANTED:
                        return True
                return False
            case ManualDeploymentClaimStatus.GRANTED:
                match next_:
                    case ManualDeploymentClaimStatus.REVOKED | ManualDeploymentClaimStatus.EXPIRED:
                        return True
                return False
            case ManualDeploymentClaimStatus.REVOKED:
                match next_:
                    case ManualDeploymentClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDeploymentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual deployment claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.updated_at) * float(self.revision), 2)

    def copy(self) -> ManualDeploymentClaim:
        return ManualDeploymentClaim(
            code=self.code,
            title=self.title,
            name=self.name,
            unit=self.unit,
            summary=self.summary,
            revision=self.revision,
            feature_name=self.feature_name,
            label=self.label,
            schema_version=self.schema_version,
            model_id=self.model_id,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_deployment_claim(code: str, title: str) -> ManualDeploymentClaim:
    """Starts a manual deployment claim in status requested."""
    return ManualDeploymentClaim(
        code=code,
        title=title,
        name="",
        unit="",
        summary="",
        revision=0,
        feature_name="",
        label="",
        schema_version=0,
        model_id="",
        updated_at=0,
        status=ManualDeploymentClaimStatus.REQUESTED,
    )


class ManualDeploymentClaimRule(Protocol):
    """A rule a manual deployment claim must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeploymentClaim) -> list[str]: ...


@dataclass
class ManualDeploymentClaimRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualDeploymentClaim) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ManualDeploymentClaimAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: ManualDeploymentClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is missing"]
        return []


@dataclass
class ManualDeploymentClaimRequiredNameRule:
    message: str

    def check(self, item: ManualDeploymentClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDeploymentClaimUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualDeploymentClaim) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDeploymentClaimNameLengthRule:
    max_length: int

    def check(self, item: ManualDeploymentClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeploymentClaimValidator:
    """Runs every rule of a manual deployment claim."""

    rules: list[ManualDeploymentClaimRule]

    def validate(self, item: ManualDeploymentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDeploymentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeploymentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_deployment_claim_validator() -> ManualDeploymentClaimValidator:
    return ManualDeploymentClaimValidator(
        rules=[ManualDeploymentClaimRevisionRangeRule(min=120, max=3600), ManualDeploymentClaimAllowedFeatureNameRule(allowed=["global", "pending"]), ManualDeploymentClaimRequiredNameRule(message="manual deployment claim needs this field"), ManualDeploymentClaimUpdatedAtRangeRule(min=120, max=3600), ManualDeploymentClaimNameLengthRule(max_length=120)],
    )


class ManualDeploymentClaimStore(Protocol):
    """Keeps manual deployment claims by code."""

    def find(self, code: str) -> ManualDeploymentClaim | None: ...

    def save(self, item: ManualDeploymentClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeploymentClaim]: ...


@dataclass
class MemoryManualDeploymentClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeploymentClaim]
    order: list[str]

    def find(self, code: str) -> ManualDeploymentClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeploymentClaim) -> None:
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

    def list(self) -> list[ManualDeploymentClaim]:
        out: list[ManualDeploymentClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_deployment_claim_store() -> ManualDeploymentClaimStore:
    return MemoryManualDeploymentClaimStore(items={}, order=[])


@dataclass
class CachedManualDeploymentClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeploymentClaimStore
    entries: dict[str, ManualDeploymentClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeploymentClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeploymentClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeploymentClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeploymentClaim]:
        return self.inner.list()


def new_cached_manual_deployment_claim_store(
    inner: MemoryManualDeploymentClaimStore,
    ttl: int,
    clock: Clock,
) -> ManualDeploymentClaimStore:
    return CachedManualDeploymentClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeploymentClaimQuery:
    """Selects manual deployment claims. Empty fields match all."""

    unit: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeploymentClaim) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeploymentClaim]) -> list[ManualDeploymentClaim]:
        matched: list[ManualDeploymentClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_deployment_claims(
    store: ManualDeploymentClaimStore,
    query: ManualDeploymentClaimQuery,
) -> list[ManualDeploymentClaim]:
    return query.apply(store.list())


class ManualDeploymentClaimModifier(Protocol):
    """One step of the manual deployment claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeploymentClaim, value: float) -> float: ...


@dataclass
class TieredManualDeploymentClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualDeploymentClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualDeploymentClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDeploymentClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualDeploymentClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualDeploymentClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualDeploymentClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDeploymentClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualDeploymentClaimEngine:
    """Runs the manual deployment claim steps in order and keeps a trace of each."""

    steps: list[ManualDeploymentClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualDeploymentClaim) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDeploymentClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_deployment_claim_engine() -> ManualDeploymentClaimEngine:
    return ManualDeploymentClaimEngine(
        steps=[TieredManualDeploymentClaimAdjuster(bounds=[6776.0, 7419.0, 9516.0], rates=[0.94, 1.13, 1.04]), RoundingManualDeploymentClaimAdjuster(step=0.5), PercentManualDeploymentClaimAdjuster(percent=-15.0), CapManualDeploymentClaimAdjuster(cap=21913.0)],
        trace=[],
        floor=3.3,
        ceiling=66270.9,
    )


@dataclass
class ManualDeploymentClaimReport:
    """Totals of manual deployment claims by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_manual_deployment_claim_report(
    title: str,
    items: list[ManualDeploymentClaim],
    clock: Clock,
) -> ManualDeploymentClaimReport:
    groups: dict[str, list[ManualDeploymentClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualDeploymentClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return ManualDeploymentClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualDeploymentClaimCoordinator:
    """Moves manual deployment claims through their life cycle and keeps a journal of what it did."""

    store: ManualDeploymentClaimStore
    validator: ManualDeploymentClaimValidator
    clock: Clock
    journal: list[str]
    engine: ManualDeploymentClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDeploymentClaimStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDeploymentClaimStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment claim {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_manual_deployment_claim_coordinator(
    store: ManualDeploymentClaimStore,
    clock: Clock,
) -> ManualDeploymentClaimCoordinator:
    return ManualDeploymentClaimCoordinator(
        store=store,
        validator=default_manual_deployment_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_deployment_claim_engine(),
    )


def merge_manual_deployment_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_deployment_claim_code(code: str) -> str:
    """Puts a manual deployment claim code in its canonical MDC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MDC-"):
        return clean
    return f"MDC-{clean.replace(' ', '-')}"
