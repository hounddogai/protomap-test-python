"""Adaptive consent windows: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveConsentWindowStatus(StrEnum):
    """Where a adaptive consent window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveConsentWindow:
    """One adaptive consent window, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    owner_id: str
    ends_at: int
    weight: float
    watermark: int
    accuracy: float
    status: AdaptiveConsentWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConsentWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConsentWindowStatus) -> bool:
        match self.status:
            case AdaptiveConsentWindowStatus.NEW:
                return next_ == AdaptiveConsentWindowStatus.DONE or next_ == AdaptiveConsentWindowStatus.FAILED
            case AdaptiveConsentWindowStatus.QUEUED:
                match next_:
                    case AdaptiveConsentWindowStatus.DONE:
                        return True
                return False
            case AdaptiveConsentWindowStatus.RUNNING:
                match next_:
                    case AdaptiveConsentWindowStatus.DONE | AdaptiveConsentWindowStatus.FAILED:
                        return True
                return False
            case AdaptiveConsentWindowStatus.DONE:
                match next_:
                    case AdaptiveConsentWindowStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveConsentWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive consent window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive consent window'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.watermark) - float(self.ends_at), 2)

    def copy(self) -> AdaptiveConsentWindow:
        return AdaptiveConsentWindow(
            code=self.code,
            title=self.title,
            tags=self.tags,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            weight=self.weight,
            watermark=self.watermark,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_consent_window(code: str, title: str) -> AdaptiveConsentWindow:
    """Starts a adaptive consent window in status new."""
    return AdaptiveConsentWindow(
        code=code,
        title=title,
        tags=[],
        owner_id="",
        ends_at=0,
        weight=0.0,
        watermark=0,
        accuracy=0.0,
        status=AdaptiveConsentWindowStatus.NEW,
    )


class AdaptiveConsentWindowRule(Protocol):
    """A rule a adaptive consent window must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConsentWindow) -> list[str]: ...


@dataclass
class AdaptiveConsentWindowOwnerIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentWindow) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentWindowTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsentWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsentWindowAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AdaptiveConsentWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class AdaptiveConsentWindowEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveConsentWindow) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveConsentWindowRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveConsentWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsentWindowRequiredOwnerIdRule:
    message: str

    def check(self, item: AdaptiveConsentWindow) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsentWindowValidator:
    """Runs every rule of a adaptive consent window."""

    rules: list[AdaptiveConsentWindowRule]

    def validate(self, item: AdaptiveConsentWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveConsentWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConsentWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_consent_window_validator() -> AdaptiveConsentWindowValidator:
    return AdaptiveConsentWindowValidator(
        rules=[AdaptiveConsentWindowOwnerIdLengthRule(max_length=64), AdaptiveConsentWindowTitleLengthRule(max_length=16), AdaptiveConsentWindowAllowedTitleRule(allowed=["global", "seasonal", "legacy"]), AdaptiveConsentWindowEndsAtRangeRule(min=16, max=255), AdaptiveConsentWindowRequiredTitleRule(message="adaptive consent window needs this field"), AdaptiveConsentWindowRequiredOwnerIdRule(message="adaptive consent window needs this field")],
    )


class AdaptiveConsentWindowStore(Protocol):
    """Keeps adaptive consent windows by code."""

    def find(self, code: str) -> AdaptiveConsentWindow | None: ...

    def save(self, item: AdaptiveConsentWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveConsentWindow]: ...


@dataclass
class MemoryAdaptiveConsentWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveConsentWindow]
    order: list[str]

    def find(self, code: str) -> AdaptiveConsentWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveConsentWindow) -> None:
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

    def list(self) -> list[AdaptiveConsentWindow]:
        out: list[AdaptiveConsentWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_consent_window_store() -> AdaptiveConsentWindowStore:
    return MemoryAdaptiveConsentWindowStore(items={}, order=[])


@dataclass
class CachedAdaptiveConsentWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveConsentWindowStore
    entries: dict[str, AdaptiveConsentWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveConsentWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveConsentWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveConsentWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveConsentWindow]:
        return self.inner.list()


def new_cached_adaptive_consent_window_store(
    inner: MemoryAdaptiveConsentWindowStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveConsentWindowStore:
    return CachedAdaptiveConsentWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveConsentWindowQuery:
    """Selects adaptive consent windows. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveConsentWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveConsentWindow]) -> list[AdaptiveConsentWindow]:
        matched: list[AdaptiveConsentWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_consent_windows(
    store: AdaptiveConsentWindowStore,
    query: AdaptiveConsentWindowQuery,
) -> list[AdaptiveConsentWindow]:
    return query.apply(store.list())


class AdaptiveConsentWindowModifier(Protocol):
    """One step of the adaptive consent window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConsentWindow, value: float) -> float: ...


@dataclass
class TitleAdaptiveConsentWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveConsentWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveConsentWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveConsentWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveConsentWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveConsentWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveConsentWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveConsentWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveConsentWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveConsentWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveConsentWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveConsentWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveConsentWindowEngine:
    """Runs the adaptive consent window steps in order and keeps a trace of each."""

    steps: list[AdaptiveConsentWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveConsentWindow) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveConsentWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_consent_window_engine() -> AdaptiveConsentWindowEngine:
    return AdaptiveConsentWindowEngine(
        steps=[TitleAdaptiveConsentWindowAdjuster(factors={"north": 1.26, "south": 1.11}), CapAdaptiveConsentWindowAdjuster(cap=4862.0), MinimumAdaptiveConsentWindowAdjuster(minimum=10.0), RoundingAdaptiveConsentWindowAdjuster(step=5.0), TieredAdaptiveConsentWindowAdjuster(bounds=[2681.0, 3760.0], rates=[0.9, 0.97]), PercentAdaptiveConsentWindowAdjuster(percent=-24.2)],
        trace=[],
        floor=2.6,
        ceiling=39386.1,
    )


@dataclass
class AdaptiveConsentWindowReport:
    """Totals of adaptive consent windows by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_adaptive_consent_window_report(
    title: str,
    items: list[AdaptiveConsentWindow],
    clock: Clock,
) -> AdaptiveConsentWindowReport:
    groups: dict[str, list[AdaptiveConsentWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveConsentWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return AdaptiveConsentWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveConsentWindowWorkflow:
    """Moves adaptive consent windows through their life cycle and keeps a journal of what it did."""

    store: AdaptiveConsentWindowStore
    validator: AdaptiveConsentWindowValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveConsentWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consent window {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveConsentWindowStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consent window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveConsentWindowStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive consent window {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_adaptive_consent_window_workflow(
    store: AdaptiveConsentWindowStore,
    clock: Clock,
) -> AdaptiveConsentWindowWorkflow:
    return AdaptiveConsentWindowWorkflow(
        store=store,
        validator=default_adaptive_consent_window_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_consent_window_engine(),
    )


def probe_adaptive_consent_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-consent-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_consent_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_consent_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_adaptive_consent_window_code(code: str) -> str:
    """Puts a adaptive consent window code in its canonical ACW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACW-"):
        return clean
    return f"ACW-{clean.replace(' ', '-')}"
