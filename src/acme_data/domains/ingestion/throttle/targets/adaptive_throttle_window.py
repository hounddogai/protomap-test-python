"""Adaptive throttle windows: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.pending_connector_checkpoint.capped_connector_quota import (
    CappedConnectorQuota,
)
from acme_data.domains.ingestion.connector.pending_connector_checkpoint.seasonal_connector_checkpoint import (
    normalize_seasonal_connector_checkpoint_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveThrottleWindowStatus(StrEnum):
    """Where a adaptive throttle window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveThrottleWindow:
    """A adaptive throttle window. Its code is unique within a tenant."""

    code: str
    label: str
    floor_value: float
    archived: bool
    pinned: bool
    ratio: float
    margin: float
    status: AdaptiveThrottleWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveThrottleWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveThrottleWindowStatus) -> bool:
        match self.status:
            case AdaptiveThrottleWindowStatus.CREATED:
                match next_:
                    case AdaptiveThrottleWindowStatus.VALIDATED:
                        return True
                return False
            case AdaptiveThrottleWindowStatus.VALIDATED:
                match next_:
                    case AdaptiveThrottleWindowStatus.PUBLISHED:
                        return True
                return False
            case AdaptiveThrottleWindowStatus.PUBLISHED:
                match next_:
                    case AdaptiveThrottleWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveThrottleWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive throttle window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive throttle window'} {self.code}"

    def projected_value(self) -> float:
        return round(self.floor_value + self.margin, 2)

    def copy(self) -> AdaptiveThrottleWindow:
        return AdaptiveThrottleWindow(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            archived=self.archived,
            pinned=self.pinned,
            ratio=self.ratio,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_throttle_window(code: str, label: str) -> AdaptiveThrottleWindow:
    """Starts a adaptive throttle window in status created."""
    return AdaptiveThrottleWindow(
        code=code,
        label=label,
        floor_value=0.0,
        archived=False,
        pinned=False,
        ratio=0.0,
        margin=0.0,
        status=AdaptiveThrottleWindowStatus.CREATED,
    )


class AdaptiveThrottleWindowRule(Protocol):
    """A rule a adaptive throttle window must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveThrottleWindow) -> list[str]: ...


@dataclass
class AdaptiveThrottleWindowRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveThrottleWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveThrottleWindowLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveThrottleWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveThrottleWindowCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveThrottleWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveThrottleWindowCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveThrottleWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveThrottleWindowRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveThrottleWindow) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveThrottleWindowMarginRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveThrottleWindow) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveThrottleWindowValidator:
    """Runs every rule of a adaptive throttle window."""

    rules: list[AdaptiveThrottleWindowRule]

    def validate(self, item: AdaptiveThrottleWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveThrottleWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveThrottleWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_throttle_window_validator() -> AdaptiveThrottleWindowValidator:
    return AdaptiveThrottleWindowValidator(
        rules=[AdaptiveThrottleWindowRequiredCodeRule(message="adaptive throttle window needs a value"), AdaptiveThrottleWindowLabelLengthRule(max_length=1000), AdaptiveThrottleWindowCodePrefixRule(prefix="X"), AdaptiveThrottleWindowCodeLengthRule(max_length=255), AdaptiveThrottleWindowRatioRangeRule(min=6.3, max=76.5), AdaptiveThrottleWindowMarginRangeRule(min=6.6, max=1229.4)],
    )


class AdaptiveThrottleWindowStore(Protocol):
    """Keeps adaptive throttle windows by code."""

    def find(self, code: str) -> AdaptiveThrottleWindow | None: ...

    def save(self, item: AdaptiveThrottleWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveThrottleWindow]: ...


@dataclass
class MemoryAdaptiveThrottleWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveThrottleWindow]
    order: list[str]

    def find(self, code: str) -> AdaptiveThrottleWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveThrottleWindow) -> None:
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

    def list(self) -> list[AdaptiveThrottleWindow]:
        out: list[AdaptiveThrottleWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_throttle_window_store() -> AdaptiveThrottleWindowStore:
    return MemoryAdaptiveThrottleWindowStore(items={}, order=[])


@dataclass
class CachedAdaptiveThrottleWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveThrottleWindowStore
    entries: dict[str, AdaptiveThrottleWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveThrottleWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveThrottleWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveThrottleWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveThrottleWindow]:
        return self.inner.list()


def new_cached_adaptive_throttle_window_store(
    inner: MemoryAdaptiveThrottleWindowStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveThrottleWindowStore:
    return CachedAdaptiveThrottleWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveThrottleWindowQuery:
    """Selects adaptive throttle windows. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveThrottleWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveThrottleWindow]) -> list[AdaptiveThrottleWindow]:
        matched: list[AdaptiveThrottleWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_throttle_windows(
    store: AdaptiveThrottleWindowStore,
    query: AdaptiveThrottleWindowQuery,
) -> list[AdaptiveThrottleWindow]:
    return query.apply(store.list())


class AdaptiveThrottleWindowStep(Protocol):
    """One step of the adaptive throttle window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveThrottleWindow, value: float) -> float: ...


@dataclass
class RoundingAdaptiveThrottleWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveThrottleWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveThrottleWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveThrottleWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveThrottleWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveThrottleWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelAdaptiveThrottleWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveThrottleWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveThrottleWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveThrottleWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveThrottleWindowEngine:
    """Runs the adaptive throttle window steps in order and keeps a trace of each."""

    steps: list[AdaptiveThrottleWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveThrottleWindow) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[AdaptiveThrottleWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_throttle_window_engine(flags: Registry) -> AdaptiveThrottleWindowEngine:
    return AdaptiveThrottleWindowEngine(
        steps=[RoundingAdaptiveThrottleWindowAdjuster(step=0.25), TieredAdaptiveThrottleWindowAdjuster(bounds=[3642.0, 6046.0, 8351.0, 9872.0], rates=[1.04, 1.0, 1.19, 1.09]), PercentAdaptiveThrottleWindowAdjuster(percent=-11.3), LabelAdaptiveThrottleWindowAdjuster(factors={"west": 0.98, "south": 0.91, "central": 1.11}), FlaggedAdaptiveThrottleWindowAdjuster(flags=flags, flag="adaptive-throttle-window-scheduled", percent=-9.7)],
        trace=[],
        floor=4.0,
        ceiling=51353.1,
    )


@dataclass
class AdaptiveThrottleWindowReport:
    """Totals of adaptive throttle windows by label."""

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


def build_adaptive_throttle_window_report(
    title: str,
    items: list[AdaptiveThrottleWindow],
    clock: Clock,
) -> AdaptiveThrottleWindowReport:
    groups: dict[str, list[AdaptiveThrottleWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveThrottleWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return AdaptiveThrottleWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveThrottleWindowManager:
    """Moves adaptive throttle windows through their life cycle and keeps a journal of what it did."""

    store: AdaptiveThrottleWindowStore
    validator: AdaptiveThrottleWindowValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveThrottleWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle window {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveThrottleWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveThrottleWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive throttle window {code} not found")
        result = self.engine.evaluate(item)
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


def new_adaptive_throttle_window_manager(
    store: AdaptiveThrottleWindowStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveThrottleWindowManager:
    return AdaptiveThrottleWindowManager(
        store=store,
        validator=default_adaptive_throttle_window_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_throttle_window_engine(flags),
    )


def classify_adaptive_throttle_window(score: float) -> str:
    """Names the band a adaptive throttle window score falls in."""
    if score < 70.2:
        return "critical"
    if score < 78.7:
        return "medium"
    if score < 94.7:
        return "elevated"
    return "minimal"


def probe_adaptive_throttle_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-throttle-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_throttle_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_throttle_window_code(code: str) -> str:
    """Puts a adaptive throttle window code in its canonical ATW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ATW-"):
        return clean
    return f"ATW-{clean.replace(' ', '-')}"


def summarize_capped_connector_quotas_for_window(items: list[CappedConnectorQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_adaptive_throttle_windows_from_quota(items: list[CappedConnectorQuota]) -> list[AdaptiveThrottleWindow]:
    out: list[AdaptiveThrottleWindow] = []
    for item in items:
        derived = new_adaptive_throttle_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_adaptive_throttle_window(item: AdaptiveThrottleWindow) -> str:
    return normalize_seasonal_connector_checkpoint_code(item.code)
