"""Primary retention windows: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryRetentionWindowStatus(StrEnum):
    """Where a primary retention window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryRetentionWindow:
    """The record of a primary retention window and its current status."""

    code: str
    name: str
    maximum: float
    threshold: float
    sequence: int
    source: str
    attempts: int
    visible: bool
    revision: int
    status: PrimaryRetentionWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRetentionWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryRetentionWindowStatus) -> bool:
        match self.status:
            case PrimaryRetentionWindowStatus.PROPOSED:
                match next_:
                    case PrimaryRetentionWindowStatus.APPROVED:
                        return True
                return False
            case PrimaryRetentionWindowStatus.APPROVED:
                return next_ == PrimaryRetentionWindowStatus.REJECTED
            case PrimaryRetentionWindowStatus.REJECTED:
                return next_ == PrimaryRetentionWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryRetentionWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary retention window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(float(self.attempts) * float(self.sequence), 2)

    def copy(self) -> PrimaryRetentionWindow:
        return PrimaryRetentionWindow(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            threshold=self.threshold,
            sequence=self.sequence,
            source=self.source,
            attempts=self.attempts,
            visible=self.visible,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_retention_window(code: str, name: str) -> PrimaryRetentionWindow:
    """Starts a primary retention window in status proposed."""
    return PrimaryRetentionWindow(
        code=code,
        name=name,
        maximum=0.0,
        threshold=0.0,
        sequence=0,
        source="",
        attempts=0,
        visible=False,
        revision=0,
        status=PrimaryRetentionWindowStatus.PROPOSED,
    )


class PrimaryRetentionWindowRule(Protocol):
    """A rule a primary retention window must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRetentionWindow) -> list[str]: ...


@dataclass
class PrimaryRetentionWindowVisibleGuardRule:
    limit: float

    def check(self, item: PrimaryRetentionWindow) -> list[str]:
        if item.visible and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while visible"]
        return []


@dataclass
class PrimaryRetentionWindowCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryRetentionWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryRetentionWindowRequiredNameRule:
    message: str

    def check(self, item: PrimaryRetentionWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionWindowNameLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionWindowAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRetentionWindow) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRetentionWindowRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRetentionWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionWindowValidator:
    """Runs every rule of a primary retention window."""

    rules: list[PrimaryRetentionWindowRule]

    def validate(self, item: PrimaryRetentionWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRetentionWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRetentionWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_retention_window_validator() -> PrimaryRetentionWindowValidator:
    return PrimaryRetentionWindowValidator(
        rules=[PrimaryRetentionWindowVisibleGuardRule(limit=0.3), PrimaryRetentionWindowCodePrefixRule(prefix="Q"), PrimaryRetentionWindowRequiredNameRule(message="primary retention window needs a value"), PrimaryRetentionWindowNameLengthRule(max_length=16), PrimaryRetentionWindowAttemptsRangeRule(min=120, max=255), PrimaryRetentionWindowRequiredCodeRule(message="primary retention window needs this field")],
    )


class PrimaryRetentionWindowStore(Protocol):
    """Keeps primary retention windows by code."""

    def find(self, code: str) -> PrimaryRetentionWindow | None: ...

    def save(self, item: PrimaryRetentionWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRetentionWindow]: ...


@dataclass
class MemoryPrimaryRetentionWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRetentionWindow]
    order: list[str]

    def find(self, code: str) -> PrimaryRetentionWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRetentionWindow) -> None:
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

    def list(self) -> list[PrimaryRetentionWindow]:
        out: list[PrimaryRetentionWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_retention_window_store() -> PrimaryRetentionWindowStore:
    return MemoryPrimaryRetentionWindowStore(items={}, order=[])


@dataclass
class CachedPrimaryRetentionWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRetentionWindowStore
    entries: dict[str, PrimaryRetentionWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRetentionWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRetentionWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRetentionWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRetentionWindow]:
        return self.inner.list()


def new_cached_primary_retention_window_store(
    inner: MemoryPrimaryRetentionWindowStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRetentionWindowStore:
    return CachedPrimaryRetentionWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRetentionWindowQuery:
    """Selects primary retention windows. Empty fields match all."""

    source: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRetentionWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRetentionWindow]) -> list[PrimaryRetentionWindow]:
        matched: list[PrimaryRetentionWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_retention_windows(
    store: PrimaryRetentionWindowStore,
    query: PrimaryRetentionWindowQuery,
) -> list[PrimaryRetentionWindow]:
    return query.apply(store.list())


class PrimaryRetentionWindowModifier(Protocol):
    """One step of the primary retention window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRetentionWindow, value: float) -> float: ...


@dataclass
class FlaggedPrimaryRetentionWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryRetentionWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryRetentionWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryRetentionWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryRetentionWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryRetentionWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourcePrimaryRetentionWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryRetentionWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryRetentionWindowEngine:
    """Runs the primary retention window steps in order and keeps a trace of each."""

    steps: list[PrimaryRetentionWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryRetentionWindow) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryRetentionWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_retention_window_engine(flags: Registry) -> PrimaryRetentionWindowEngine:
    return PrimaryRetentionWindowEngine(
        steps=[FlaggedPrimaryRetentionWindowAdjuster(flags=flags, flag="primary-retention-window-scheduled", percent=-2.0), MinimumPrimaryRetentionWindowAdjuster(minimum=36.6), RoundingPrimaryRetentionWindowAdjuster(step=1.0), SourcePrimaryRetentionWindowAdjuster(factors={"west": 1.11, "retail": 1.25})],
        trace=[],
        floor=2.4,
        ceiling=31257.1,
    )


@dataclass
class PrimaryRetentionWindowView:
    """How screens and exports show a primary retention window."""

    code: str
    name: str
    maximum_text: str
    threshold: str
    sequence_text: str
    source: str
    attempts: str
    visible_text: str
    revision: str
    status_label: str


def to_primary_retention_window_view(item: PrimaryRetentionWindow) -> PrimaryRetentionWindowView:
    return PrimaryRetentionWindowView(
        code=item.code,
        name=item.name,
        maximum_text=format(item.maximum, ".2f"),
        threshold=format(item.threshold, ".2f"),
        sequence_text=str(item.sequence),
        source=item.source,
        attempts=str(item.attempts),
        visible_text=f"{item.visible}",
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_primary_retention_window_views(items: list[PrimaryRetentionWindow]) -> list[PrimaryRetentionWindowView]:
    views: list[PrimaryRetentionWindowView] = []
    for item in items:
        views.append(to_primary_retention_window_view(item))
    return views


def sum_primary_retention_window_view(view: PrimaryRetentionWindowView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_threshold = float(view.threshold)
    parsed_sequence = int(view.sequence_text)
    return parsed_maximum + parsed_threshold + float(parsed_sequence)


@dataclass
class PrimaryRetentionWindowReport:
    """Totals of primary retention windows by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_primary_retention_window_report(
    title: str,
    items: list[PrimaryRetentionWindow],
    clock: Clock,
) -> PrimaryRetentionWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryRetentionWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryRetentionWindowCoordinator:
    """Moves primary retention windows through their life cycle and keeps a journal of what it did."""

    store: PrimaryRetentionWindowStore
    validator: PrimaryRetentionWindowValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryRetentionWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary retention window {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryRetentionWindowStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary retention window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryRetentionWindowStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary retention window {code} not found")
        result = self.engine.run(item)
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


def new_primary_retention_window_coordinator(
    store: PrimaryRetentionWindowStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryRetentionWindowCoordinator:
    return PrimaryRetentionWindowCoordinator(
        store=store,
        validator=default_primary_retention_window_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_retention_window_engine(flags),
    )


def probe_primary_retention_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-retention-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_primary_retention_window(score: float) -> str:
    """Names the band a primary retention window score falls in."""
    if score < 30.2:
        return "medium"
    if score < 60.1:
        return "critical"
    return "elevated"


def primary_retention_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_retention_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
