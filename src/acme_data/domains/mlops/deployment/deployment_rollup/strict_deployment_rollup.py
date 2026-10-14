"""Strict deployment rollups: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictDeploymentRollupStatus(StrEnum):
    """Where a strict deployment rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictDeploymentRollup:
    """A strict deployment rollup. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    row_count: int
    retries: int
    job_id: str
    batch_size: int
    summary: str
    window_days: int
    name: str
    status: StrictDeploymentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeploymentRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictDeploymentRollupStatus) -> bool:
        match self.status:
            case StrictDeploymentRollupStatus.OPEN:
                match next_:
                    case StrictDeploymentRollupStatus.IN_REVIEW | StrictDeploymentRollupStatus.REOPENED:
                        return True
                return False
            case StrictDeploymentRollupStatus.IN_REVIEW:
                match next_:
                    case StrictDeploymentRollupStatus.RESOLVED:
                        return True
                return False
            case StrictDeploymentRollupStatus.RESOLVED:
                match next_:
                    case StrictDeploymentRollupStatus.REOPENED | StrictDeploymentRollupStatus.ARCHIVED:
                        return True
                return False
            case StrictDeploymentRollupStatus.REOPENED:
                match next_:
                    case StrictDeploymentRollupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictDeploymentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict deployment rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(float(self.retries) - float(self.window_days), 2)

    def copy(self) -> StrictDeploymentRollup:
        return StrictDeploymentRollup(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            row_count=self.row_count,
            retries=self.retries,
            job_id=self.job_id,
            batch_size=self.batch_size,
            summary=self.summary,
            window_days=self.window_days,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_deployment_rollup(code: str, label: str) -> StrictDeploymentRollup:
    """Starts a strict deployment rollup in status open."""
    return StrictDeploymentRollup(
        code=code,
        label=label,
        bytes_scanned=0,
        row_count=0,
        retries=0,
        job_id="",
        batch_size=0,
        summary="",
        window_days=0,
        name="",
        status=StrictDeploymentRollupStatus.OPEN,
    )


class StrictDeploymentRollupRule(Protocol):
    """A rule a strict deployment rollup must pass. Check returns its problems, or none."""

    def check(self, item: StrictDeploymentRollup) -> list[str]: ...


@dataclass
class StrictDeploymentRollupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: StrictDeploymentRollup) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class StrictDeploymentRollupRequiredJobIdRule:
    message: str

    def check(self, item: StrictDeploymentRollup) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeploymentRollupSummaryLengthRule:
    max_length: int

    def check(self, item: StrictDeploymentRollup) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeploymentRollupValidator:
    """Runs every rule of a strict deployment rollup."""

    rules: list[StrictDeploymentRollupRule]

    def validate(self, item: StrictDeploymentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictDeploymentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDeploymentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_deployment_rollup_validator() -> StrictDeploymentRollupValidator:
    return StrictDeploymentRollupValidator(
        rules=[StrictDeploymentRollupBytesScannedRangeRule(min=32, max=120), StrictDeploymentRollupRequiredJobIdRule(message="strict deployment rollup needs an entry"), StrictDeploymentRollupSummaryLengthRule(max_length=120)],
    )


class StrictDeploymentRollupStore(Protocol):
    """Keeps strict deployment rollups by code."""

    def find(self, code: str) -> StrictDeploymentRollup | None: ...

    def save(self, item: StrictDeploymentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDeploymentRollup]: ...


@dataclass
class MemoryStrictDeploymentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDeploymentRollup]
    order: list[str]

    def find(self, code: str) -> StrictDeploymentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDeploymentRollup) -> None:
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

    def list(self) -> list[StrictDeploymentRollup]:
        out: list[StrictDeploymentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_deployment_rollup_store() -> StrictDeploymentRollupStore:
    return MemoryStrictDeploymentRollupStore(items={}, order=[])


@dataclass
class CachedStrictDeploymentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDeploymentRollupStore
    entries: dict[str, StrictDeploymentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDeploymentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDeploymentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDeploymentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDeploymentRollup]:
        return self.inner.list()


def new_cached_strict_deployment_rollup_store(
    inner: MemoryStrictDeploymentRollupStore,
    ttl: int,
    clock: Clock,
) -> StrictDeploymentRollupStore:
    return CachedStrictDeploymentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDeploymentRollupQuery:
    """Selects strict deployment rollups. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDeploymentRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDeploymentRollup]) -> list[StrictDeploymentRollup]:
        matched: list[StrictDeploymentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_deployment_rollups(
    store: StrictDeploymentRollupStore,
    query: StrictDeploymentRollupQuery,
) -> list[StrictDeploymentRollup]:
    return query.apply(store.list())


class StrictDeploymentRollupAdjuster(Protocol):
    """One step of the strict deployment rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDeploymentRollup, value: float) -> float: ...


@dataclass
class StrictDeploymentRollupRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: StrictDeploymentRollup, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedStrictDeploymentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictDeploymentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelStrictDeploymentRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictDeploymentRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictDeploymentRollupEngine:
    """Runs the strict deployment rollup steps in order and keeps a trace of each."""

    steps: list[StrictDeploymentRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictDeploymentRollup) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictDeploymentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_deployment_rollup_engine(flags: Registry) -> StrictDeploymentRollupEngine:
    return StrictDeploymentRollupEngine(
        steps=[StrictDeploymentRollupRetriesOffsetAdjuster(weight=0.4), FlaggedStrictDeploymentRollupAdjuster(flags=flags, flag="strict-deployment-rollup-pending", percent=-1.2), LabelStrictDeploymentRollupAdjuster(factors={"online": 1.07, "north": 0.84, "west": 0.81})],
        trace=[],
        floor=0.2,
        ceiling=55605.8,
    )


@dataclass
class StrictDeploymentRollupView:
    """How screens and exports show a strict deployment rollup."""

    code: str
    label: str
    bytes_scanned: str
    row_count: str
    retries_text: str
    job_id: str
    batch_size_text: str
    summary: str
    window_days: str
    name: str
    status_label: str


def to_strict_deployment_rollup_view(item: StrictDeploymentRollup) -> StrictDeploymentRollupView:
    return StrictDeploymentRollupView(
        code=item.code,
        label=truncate(item.label, 80),
        bytes_scanned=str(item.bytes_scanned),
        row_count=str(item.row_count),
        retries_text=str(item.retries),
        job_id=item.job_id,
        batch_size_text=str(item.batch_size),
        summary=item.summary,
        window_days=str(item.window_days),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_strict_deployment_rollup_views(items: list[StrictDeploymentRollup]) -> list[StrictDeploymentRollupView]:
    views: list[StrictDeploymentRollupView] = []
    for item in items:
        views.append(to_strict_deployment_rollup_view(item))
    return views


def sum_strict_deployment_rollup_view(view: StrictDeploymentRollupView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_row_count = int(view.row_count)
    parsed_retries = int(view.retries_text)
    return float(parsed_bytes_scanned) + float(parsed_row_count) + float(parsed_retries)


@dataclass
class StrictDeploymentRollupManager:
    """Moves strict deployment rollups through their life cycle and keeps a journal of what it did."""

    store: StrictDeploymentRollupStore
    validator: StrictDeploymentRollupValidator
    clock: Clock
    journal: list[str]
    engine: StrictDeploymentRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict deployment rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictDeploymentRollupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict deployment rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictDeploymentRollupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict deployment rollup {code} not found")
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


def new_strict_deployment_rollup_manager(
    store: StrictDeploymentRollupStore,
    clock: Clock,
    flags: Registry,
) -> StrictDeploymentRollupManager:
    return StrictDeploymentRollupManager(
        store=store,
        validator=default_strict_deployment_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_deployment_rollup_engine(flags),
    )


def strict_deployment_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_strict_deployment_rollup_code(code: str) -> str:
    """Puts a strict deployment rollup code in its canonical SDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDR-"):
        return clean
    return f"SDR-{clean.replace(' ', '-')}"
