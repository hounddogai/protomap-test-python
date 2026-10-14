"""Seasonal replay manifests: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalReplayManifestStatus(StrEnum):
    """Where a seasonal replay manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalReplayManifest:
    """A seasonal replay manifest as the replay team keeps it."""

    code: str
    label: str
    drift: float
    phone: str
    limit: int
    status: SeasonalReplayManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalReplayManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalReplayManifestStatus) -> bool:
        match self.status:
            case SeasonalReplayManifestStatus.NEW:
                return next_ == SeasonalReplayManifestStatus.FAILED
            case SeasonalReplayManifestStatus.QUEUED:
                return next_ == SeasonalReplayManifestStatus.DONE or next_ == SeasonalReplayManifestStatus.FAILED
            case SeasonalReplayManifestStatus.RUNNING:
                match next_:
                    case SeasonalReplayManifestStatus.DONE | SeasonalReplayManifestStatus.FAILED:
                        return True
                return False
            case SeasonalReplayManifestStatus.DONE:
                match next_:
                    case SeasonalReplayManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalReplayManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal replay manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.drift + float(self.limit), 2)

    def copy(self) -> SeasonalReplayManifest:
        return SeasonalReplayManifest(
            code=self.code,
            label=self.label,
            drift=self.drift,
            phone=self.phone,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_replay_manifest(code: str, label: str) -> SeasonalReplayManifest:
    """Starts a seasonal replay manifest in status new."""
    return SeasonalReplayManifest(
        code=code,
        label=label,
        drift=0.0,
        phone="",
        limit=0,
        status=SeasonalReplayManifestStatus.NEW,
    )


class SeasonalReplayManifestRule(Protocol):
    """A rule a seasonal replay manifest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalReplayManifest) -> list[str]: ...


@dataclass
class SeasonalReplayManifestDriftRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalReplayManifest) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class SeasonalReplayManifestCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalReplayManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalReplayManifestRequiredCodeRule:
    message: str

    def check(self, item: SeasonalReplayManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalReplayManifestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalReplayManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalReplayManifestValidator:
    """Runs every rule of a seasonal replay manifest."""

    rules: list[SeasonalReplayManifestRule]

    def validate(self, item: SeasonalReplayManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalReplayManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalReplayManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_replay_manifest_validator() -> SeasonalReplayManifestValidator:
    return SeasonalReplayManifestValidator(
        rules=[SeasonalReplayManifestDriftRangeRule(min=6.9, max=542.9), SeasonalReplayManifestCodePrefixRule(prefix="ACM"), SeasonalReplayManifestRequiredCodeRule(message="seasonal replay manifest needs a value"), SeasonalReplayManifestCodeLengthRule(max_length=80)],
    )


class SeasonalReplayManifestStore(Protocol):
    """Keeps seasonal replay manifests by code."""

    def find(self, code: str) -> SeasonalReplayManifest | None: ...

    def save(self, item: SeasonalReplayManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalReplayManifest]: ...


@dataclass
class MemorySeasonalReplayManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalReplayManifest]
    order: list[str]

    def find(self, code: str) -> SeasonalReplayManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalReplayManifest) -> None:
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

    def list(self) -> list[SeasonalReplayManifest]:
        out: list[SeasonalReplayManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_replay_manifest_store() -> SeasonalReplayManifestStore:
    return MemorySeasonalReplayManifestStore(items={}, order=[])


@dataclass
class CachedSeasonalReplayManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalReplayManifestStore
    entries: dict[str, SeasonalReplayManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalReplayManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalReplayManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalReplayManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalReplayManifest]:
        return self.inner.list()


def new_cached_seasonal_replay_manifest_store(
    inner: MemorySeasonalReplayManifestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalReplayManifestStore:
    return CachedSeasonalReplayManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalReplayManifestQuery:
    """Selects seasonal replay manifests. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalReplayManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalReplayManifest]) -> list[SeasonalReplayManifest]:
        matched: list[SeasonalReplayManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_replay_manifests(
    store: SeasonalReplayManifestStore,
    query: SeasonalReplayManifestQuery,
) -> list[SeasonalReplayManifest]:
    return query.apply(store.list())


class SeasonalReplayManifestStep(Protocol):
    """One step of the seasonal replay manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalReplayManifest, value: float) -> float: ...


@dataclass
class PercentSeasonalReplayManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalReplayManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalReplayManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalReplayManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelSeasonalReplayManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalReplayManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalReplayManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalReplayManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalReplayManifestEngine:
    """Runs the seasonal replay manifest steps in order and keeps a trace of each."""

    steps: list[SeasonalReplayManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalReplayManifest) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalReplayManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_replay_manifest_engine(flags: Registry) -> SeasonalReplayManifestEngine:
    return SeasonalReplayManifestEngine(
        steps=[PercentSeasonalReplayManifestAdjuster(percent=-18.3), RoundingSeasonalReplayManifestAdjuster(step=5.0), LabelSeasonalReplayManifestAdjuster(factors={"north": 0.84}), FlaggedSeasonalReplayManifestAdjuster(flags=flags, flag="seasonal-replay-manifest-rolling", percent=-7.2)],
        trace=[],
        floor=4.0,
        ceiling=76944.9,
    )


@dataclass
class SeasonalReplayManifestView:
    """How screens and exports show a seasonal replay manifest."""

    code: str
    label: str
    drift: str
    phone_text: str
    limit: str
    status_label: str


def to_seasonal_replay_manifest_view(item: SeasonalReplayManifest) -> SeasonalReplayManifestView:
    return SeasonalReplayManifestView(
        code=item.code,
        label=truncate(item.label, 64),
        drift=format(item.drift, ".2f"),
        phone_text=item.phone,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_replay_manifest_views(items: list[SeasonalReplayManifest]) -> list[SeasonalReplayManifestView]:
    views: list[SeasonalReplayManifestView] = []
    for item in items:
        views.append(to_seasonal_replay_manifest_view(item))
    return views


def sum_seasonal_replay_manifest_view(view: SeasonalReplayManifestView) -> float:
    parsed_drift = float(view.drift)
    parsed_limit = int(view.limit)
    return parsed_drift + float(parsed_limit)


@dataclass
class SeasonalReplayManifestReport:
    """Totals of seasonal replay manifests by label."""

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


def build_seasonal_replay_manifest_report(
    title: str,
    items: list[SeasonalReplayManifest],
    clock: Clock,
) -> SeasonalReplayManifestReport:
    groups: dict[str, list[SeasonalReplayManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalReplayManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return SeasonalReplayManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_replay_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_replay_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_seasonal_replay_manifest(score: float) -> str:
    """Names the band a seasonal replay manifest score falls in."""
    if score < 4.8:
        return "ok"
    if score < 32.3:
        return "elevated"
    if score < 97.7:
        return "minimal"
    return "watch"
