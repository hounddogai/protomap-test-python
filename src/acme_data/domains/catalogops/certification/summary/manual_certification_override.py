"""Manual certification overrides: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualCertificationOverrideStatus(StrEnum):
    """Where a manual certification override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualCertificationOverride:
    """The record of a manual certification override and its current status."""

    code: str
    label: str
    reviewer: str
    ends_at: int
    bytes_scanned: int
    attributes: dict[str, str]
    expires_at: int
    active: bool
    status: ManualCertificationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCertificationOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualCertificationOverrideStatus) -> bool:
        match self.status:
            case ManualCertificationOverrideStatus.CREATED:
                return next_ == ManualCertificationOverrideStatus.VALIDATED
            case ManualCertificationOverrideStatus.VALIDATED:
                match next_:
                    case ManualCertificationOverrideStatus.RETIRED:
                        return True
                return False
            case ManualCertificationOverrideStatus.PUBLISHED:
                return next_ == ManualCertificationOverrideStatus.RETIRED
        return False

    def move_to(self, next_: ManualCertificationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual certification override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.ends_at) + float(self.bytes_scanned), 2)

    def copy(self) -> ManualCertificationOverride:
        return ManualCertificationOverride(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            bytes_scanned=self.bytes_scanned,
            attributes=self.attributes,
            expires_at=self.expires_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_certification_override(code: str, label: str) -> ManualCertificationOverride:
    """Starts a manual certification override in status created."""
    return ManualCertificationOverride(
        code=code,
        label=label,
        reviewer="",
        ends_at=0,
        bytes_scanned=0,
        attributes={},
        expires_at=0,
        active=False,
        status=ManualCertificationOverrideStatus.CREATED,
    )


class ManualCertificationOverrideRule(Protocol):
    """A rule a manual certification override must pass. Check returns its problems, or none."""

    def check(self, item: ManualCertificationOverride) -> list[str]: ...


@dataclass
class ManualCertificationOverrideLabelLengthRule:
    max_length: int

    def check(self, item: ManualCertificationOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCertificationOverrideEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualCertificationOverride) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCertificationOverrideBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ManualCertificationOverride) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCertificationOverrideExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualCertificationOverride) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ManualCertificationOverrideValidator:
    """Runs every rule of a manual certification override."""

    rules: list[ManualCertificationOverrideRule]

    def validate(self, item: ManualCertificationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualCertificationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCertificationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_certification_override_validator() -> ManualCertificationOverrideValidator:
    return ManualCertificationOverrideValidator(
        rules=[ManualCertificationOverrideLabelLengthRule(max_length=16), ManualCertificationOverrideEndsAtRangeRule(min=255, max=86400), ManualCertificationOverrideBytesScannedRangeRule(min=120, max=120), ManualCertificationOverrideExpiresAtRangeRule(min=16, max=80)],
    )


class ManualCertificationOverrideStore(Protocol):
    """Keeps manual certification overrides by code."""

    def find(self, code: str) -> ManualCertificationOverride | None: ...

    def save(self, item: ManualCertificationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCertificationOverride]: ...


@dataclass
class MemoryManualCertificationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCertificationOverride]
    order: list[str]

    def find(self, code: str) -> ManualCertificationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCertificationOverride) -> None:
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

    def list(self) -> list[ManualCertificationOverride]:
        out: list[ManualCertificationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_certification_override_store() -> ManualCertificationOverrideStore:
    return MemoryManualCertificationOverrideStore(items={}, order=[])


@dataclass
class CachedManualCertificationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCertificationOverrideStore
    entries: dict[str, ManualCertificationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCertificationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCertificationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCertificationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCertificationOverride]:
        return self.inner.list()


def new_cached_manual_certification_override_store(
    inner: MemoryManualCertificationOverrideStore,
    ttl: int,
    clock: Clock,
) -> ManualCertificationOverrideStore:
    return CachedManualCertificationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCertificationOverrideQuery:
    """Selects manual certification overrides. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCertificationOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCertificationOverride]) -> list[ManualCertificationOverride]:
        matched: list[ManualCertificationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_certification_overrides(
    store: ManualCertificationOverrideStore,
    query: ManualCertificationOverrideQuery,
) -> list[ManualCertificationOverride]:
    return query.apply(store.list())


class ManualCertificationOverrideStep(Protocol):
    """One step of the manual certification override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCertificationOverride, value: float) -> float: ...


@dataclass
class CapManualCertificationOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualCertificationOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualCertificationOverrideBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ManualCertificationOverride, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PercentManualCertificationOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualCertificationOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualCertificationOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualCertificationOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualCertificationOverrideEngine:
    """Runs the manual certification override steps in order and keeps a trace of each."""

    steps: list[ManualCertificationOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualCertificationOverride) -> float:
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

    def evaluate_all(self, items: list[ManualCertificationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_certification_override_engine() -> ManualCertificationOverrideEngine:
    return ManualCertificationOverrideEngine(
        steps=[CapManualCertificationOverrideAdjuster(cap=7794.0), ManualCertificationOverrideBytesScannedOffsetAdjuster(weight=0.87), PercentManualCertificationOverrideAdjuster(percent=2.8), RoundingManualCertificationOverrideAdjuster(step=0.25)],
        trace=[],
        floor=3.9,
        ceiling=14683.8,
    )


@dataclass
class ManualCertificationOverrideReport:
    """Totals of manual certification overrides by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_manual_certification_override_report(
    title: str,
    items: list[ManualCertificationOverride],
    clock: Clock,
) -> ManualCertificationOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualCertificationOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualCertificationOverrideService:
    """Moves manual certification overrides through their life cycle and keeps a journal of what it did."""

    store: ManualCertificationOverrideStore
    validator: ManualCertificationOverrideValidator
    clock: Clock
    journal: list[str]
    engine: ManualCertificationOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualCertificationOverrideStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualCertificationOverrideStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_certification_override_service(
    store: ManualCertificationOverrideStore,
    clock: Clock,
) -> ManualCertificationOverrideService:
    return ManualCertificationOverrideService(
        store=store,
        validator=default_manual_certification_override_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_certification_override_engine(),
    )


def manual_certification_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37159.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37159.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_certification_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_certification_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-certification-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
