"""Pending steward bundles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingStewardBundleStatus(StrEnum):
    """Where a pending steward bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingStewardBundle:
    """A pending steward bundle as the steward team keeps it."""

    code: str
    title: str
    ratio: float
    sample_rate: float
    partition: str
    starts_at: int
    maximum: float
    channel: str
    cost: float
    visible: bool
    status: PendingStewardBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingStewardBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingStewardBundleStatus) -> bool:
        match self.status:
            case PendingStewardBundleStatus.PROPOSED:
                return next_ == PendingStewardBundleStatus.REJECTED or next_ == PendingStewardBundleStatus.WITHDRAWN
            case PendingStewardBundleStatus.APPROVED:
                match next_:
                    case PendingStewardBundleStatus.REJECTED | PendingStewardBundleStatus.WITHDRAWN:
                        return True
                return False
            case PendingStewardBundleStatus.REJECTED:
                match next_:
                    case PendingStewardBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingStewardBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending steward bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.starts_at) - self.cost, 2)

    def copy(self) -> PendingStewardBundle:
        return PendingStewardBundle(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            sample_rate=self.sample_rate,
            partition=self.partition,
            starts_at=self.starts_at,
            maximum=self.maximum,
            channel=self.channel,
            cost=self.cost,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_steward_bundle(code: str, title: str) -> PendingStewardBundle:
    """Starts a pending steward bundle in status proposed."""
    return PendingStewardBundle(
        code=code,
        title=title,
        ratio=0.0,
        sample_rate=0.0,
        partition="",
        starts_at=0,
        maximum=0.0,
        channel="",
        cost=0.0,
        visible=False,
        status=PendingStewardBundleStatus.PROPOSED,
    )


class PendingStewardBundleRule(Protocol):
    """A rule a pending steward bundle must pass. Check returns its problems, or none."""

    def check(self, item: PendingStewardBundle) -> list[str]: ...


@dataclass
class PendingStewardBundleChannelLengthRule:
    max_length: int

    def check(self, item: PendingStewardBundle) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingStewardBundleVisibleGuardRule:
    limit: float

    def check(self, item: PendingStewardBundle) -> list[str]:
        if item.visible and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class PendingStewardBundleRequiredChannelRule:
    message: str

    def check(self, item: PendingStewardBundle) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingStewardBundlePartitionLengthRule:
    max_length: int

    def check(self, item: PendingStewardBundle) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingStewardBundleRequiredPartitionRule:
    message: str

    def check(self, item: PendingStewardBundle) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingStewardBundleValidator:
    """Runs every rule of a pending steward bundle."""

    rules: list[PendingStewardBundleRule]

    def validate(self, item: PendingStewardBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingStewardBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingStewardBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_steward_bundle_validator() -> PendingStewardBundleValidator:
    return PendingStewardBundleValidator(
        rules=[PendingStewardBundleChannelLengthRule(max_length=1000), PendingStewardBundleVisibleGuardRule(limit=3.9), PendingStewardBundleRequiredChannelRule(message="pending steward bundle needs an entry"), PendingStewardBundlePartitionLengthRule(max_length=32), PendingStewardBundleRequiredPartitionRule(message="pending steward bundle needs a value")],
    )


class PendingStewardBundleStore(Protocol):
    """Keeps pending steward bundles by code."""

    def find(self, code: str) -> PendingStewardBundle | None: ...

    def save(self, item: PendingStewardBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingStewardBundle]: ...


@dataclass
class MemoryPendingStewardBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingStewardBundle]
    order: list[str]

    def find(self, code: str) -> PendingStewardBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingStewardBundle) -> None:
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

    def list(self) -> list[PendingStewardBundle]:
        out: list[PendingStewardBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_steward_bundle_store() -> PendingStewardBundleStore:
    return MemoryPendingStewardBundleStore(items={}, order=[])


@dataclass
class CachedPendingStewardBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingStewardBundleStore
    entries: dict[str, PendingStewardBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingStewardBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingStewardBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingStewardBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingStewardBundle]:
        return self.inner.list()


def new_cached_pending_steward_bundle_store(
    inner: MemoryPendingStewardBundleStore,
    ttl: int,
    clock: Clock,
) -> PendingStewardBundleStore:
    return CachedPendingStewardBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingStewardBundleQuery:
    """Selects pending steward bundles. Empty fields match all."""

    channel: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingStewardBundle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingStewardBundle]) -> list[PendingStewardBundle]:
        matched: list[PendingStewardBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_steward_bundles(
    store: PendingStewardBundleStore,
    query: PendingStewardBundleQuery,
) -> list[PendingStewardBundle]:
    return query.apply(store.list())


class PendingStewardBundleModifier(Protocol):
    """One step of the pending steward bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingStewardBundle, value: float) -> float: ...


@dataclass
class TieredPendingStewardBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingStewardBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingStewardBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingStewardBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPendingStewardBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingStewardBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingStewardBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingStewardBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPendingStewardBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingStewardBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelPendingStewardBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PendingStewardBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingStewardBundleEngine:
    """Runs the pending steward bundle steps in order and keeps a trace of each."""

    steps: list[PendingStewardBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingStewardBundle) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[PendingStewardBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_steward_bundle_engine(flags: Registry) -> PendingStewardBundleEngine:
    return PendingStewardBundleEngine(
        steps=[TieredPendingStewardBundleAdjuster(bounds=[2863.0, 9018.0], rates=[0.84, 1.06]), PercentPendingStewardBundleAdjuster(percent=15.7), FlaggedPendingStewardBundleAdjuster(flags=flags, flag="pending-steward-bundle-tiered", percent=-3.8), MinimumPendingStewardBundleAdjuster(minimum=44.9), CapPendingStewardBundleAdjuster(cap=21775.0), ChannelPendingStewardBundleAdjuster(factors={"central": 1.07, "online": 1.16})],
        trace=[],
        floor=3.7,
        ceiling=23670.2,
    )


@dataclass
class PendingStewardBundleView:
    """How screens and exports show a pending steward bundle."""

    code: str
    title: str
    ratio: str
    sample_rate: str
    partition: str
    starts_at_text: str
    maximum: str
    channel: str
    cost_text: str
    visible: str
    status_label: str


def to_pending_steward_bundle_view(item: PendingStewardBundle) -> PendingStewardBundleView:
    return PendingStewardBundleView(
        code=item.code,
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        partition=item.partition,
        starts_at_text=str(item.starts_at),
        maximum=format(item.maximum, ".2f"),
        channel=item.channel,
        cost_text=format(item.cost, ".2f"),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_pending_steward_bundle_views(items: list[PendingStewardBundle]) -> list[PendingStewardBundleView]:
    views: list[PendingStewardBundleView] = []
    for item in items:
        views.append(to_pending_steward_bundle_view(item))
    return views


def sum_pending_steward_bundle_view(view: PendingStewardBundleView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_sample_rate = float(view.sample_rate)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_ratio + parsed_sample_rate + float(parsed_starts_at)


@dataclass
class PendingStewardBundleReport:
    """Totals of pending steward bundles by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_pending_steward_bundle_report(
    title: str,
    items: list[PendingStewardBundle],
    clock: Clock,
) -> PendingStewardBundleReport:
    groups: dict[str, list[PendingStewardBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingStewardBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return PendingStewardBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingStewardBundleDesk:
    """Moves pending steward bundles through their life cycle and keeps a journal of what it did."""

    store: PendingStewardBundleStore
    validator: PendingStewardBundleValidator
    clock: Clock
    journal: list[str]
    engine: PendingStewardBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending steward bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingStewardBundleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending steward bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingStewardBundleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending steward bundle {code} not found")
        result = self.engine.evaluate(item)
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


def new_pending_steward_bundle_desk(
    store: PendingStewardBundleStore,
    clock: Clock,
    flags: Registry,
) -> PendingStewardBundleDesk:
    return PendingStewardBundleDesk(
        store=store,
        validator=default_pending_steward_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_steward_bundle_engine(flags),
    )


def normalize_pending_steward_bundle_code(code: str) -> str:
    """Puts a pending steward bundle code in its canonical PSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSB-"):
        return clean
    return f"PSB-{clean.replace(' ', '-')}"


def merge_pending_steward_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_steward_bundle(score: float) -> str:
    """Names the band a pending steward bundle score falls in."""
    if score < 24.4:
        return "watch"
    if score < 27.2:
        return "high"
    if score < 60.2:
        return "critical"
    if score < 99.0:
        return "ok"
    return "minimal"


def pending_steward_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62889.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62889.0:
            break
        spent += amount
        accepted += 1
    return accepted
