"""Default view checkpoints: the record, its validation rules, stores, calculation, views, reports, and policies."""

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


class DefaultViewCheckpointStatus(StrEnum):
    """Where a default view checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultViewCheckpoint:
    """One default view checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    dataset_id: str
    starts_at: int
    null_ratio: float
    locale: str
    status: DefaultViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultViewCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultViewCheckpointStatus) -> bool:
        match self.status:
            case DefaultViewCheckpointStatus.IDLE:
                return next_ == DefaultViewCheckpointStatus.STOPPED
            case DefaultViewCheckpointStatus.WARMING:
                match next_:
                    case DefaultViewCheckpointStatus.DRAINING:
                        return True
                return False
            case DefaultViewCheckpointStatus.READY:
                match next_:
                    case DefaultViewCheckpointStatus.DRAINING | DefaultViewCheckpointStatus.STOPPED:
                        return True
                return False
            case DefaultViewCheckpointStatus.DRAINING:
                match next_:
                    case DefaultViewCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.starts_at) * self.null_ratio, 2)

    def copy(self) -> DefaultViewCheckpoint:
        return DefaultViewCheckpoint(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            dataset_id=self.dataset_id,
            starts_at=self.starts_at,
            null_ratio=self.null_ratio,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_view_checkpoint(code: str, label: str) -> DefaultViewCheckpoint:
    """Starts a default view checkpoint in status idle."""
    return DefaultViewCheckpoint(
        code=code,
        label=label,
        attributes={},
        dataset_id="",
        starts_at=0,
        null_ratio=0.0,
        locale="",
        status=DefaultViewCheckpointStatus.IDLE,
    )


class DefaultViewCheckpointRule(Protocol):
    """A rule a default view checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DefaultViewCheckpoint) -> list[str]: ...


@dataclass
class DefaultViewCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DefaultViewCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultViewCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: DefaultViewCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultViewCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: DefaultViewCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultViewCheckpointDatasetIdLengthRule:
    max_length: int

    def check(self, item: DefaultViewCheckpoint) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultViewCheckpointValidator:
    """Runs every rule of a default view checkpoint."""

    rules: list[DefaultViewCheckpointRule]

    def validate(self, item: DefaultViewCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultViewCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultViewCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_view_checkpoint_validator() -> DefaultViewCheckpointValidator:
    return DefaultViewCheckpointValidator(
        rules=[DefaultViewCheckpointCodeLengthRule(max_length=86400), DefaultViewCheckpointLabelLengthRule(max_length=1000), DefaultViewCheckpointCodePrefixRule(prefix="X"), DefaultViewCheckpointDatasetIdLengthRule(max_length=86400)],
    )


class DefaultViewCheckpointStore(Protocol):
    """Keeps default view checkpoints by code."""

    def find(self, code: str) -> DefaultViewCheckpoint | None: ...

    def save(self, item: DefaultViewCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultViewCheckpoint]: ...


@dataclass
class MemoryDefaultViewCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultViewCheckpoint]
    order: list[str]

    def find(self, code: str) -> DefaultViewCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultViewCheckpoint) -> None:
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

    def list(self) -> list[DefaultViewCheckpoint]:
        out: list[DefaultViewCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_view_checkpoint_store() -> DefaultViewCheckpointStore:
    return MemoryDefaultViewCheckpointStore(items={}, order=[])


@dataclass
class CachedDefaultViewCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultViewCheckpointStore
    entries: dict[str, DefaultViewCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultViewCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultViewCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultViewCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultViewCheckpoint]:
        return self.inner.list()


def new_cached_default_view_checkpoint_store(
    inner: MemoryDefaultViewCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DefaultViewCheckpointStore:
    return CachedDefaultViewCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultViewCheckpointQuery:
    """Selects default view checkpoints. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultViewCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultViewCheckpoint]) -> list[DefaultViewCheckpoint]:
        matched: list[DefaultViewCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_view_checkpoints(
    store: DefaultViewCheckpointStore,
    query: DefaultViewCheckpointQuery,
) -> list[DefaultViewCheckpoint]:
    return query.apply(store.list())


class DefaultViewCheckpointModifier(Protocol):
    """One step of the default view checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultViewCheckpoint, value: float) -> float: ...


@dataclass
class CapDefaultViewCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultViewCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultViewCheckpointStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: DefaultViewCheckpoint, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumDefaultViewCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultViewCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultViewCheckpointEngine:
    """Runs the default view checkpoint steps in order and keeps a trace of each."""

    steps: list[DefaultViewCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultViewCheckpoint) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultViewCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_view_checkpoint_engine() -> DefaultViewCheckpointEngine:
    return DefaultViewCheckpointEngine(
        steps=[CapDefaultViewCheckpointAdjuster(cap=47318.0), DefaultViewCheckpointStartsAtOffsetAdjuster(weight=0.28), MinimumDefaultViewCheckpointAdjuster(minimum=45.6)],
        trace=[],
        floor=3.8,
        ceiling=17462.1,
    )


@dataclass
class DefaultViewCheckpointView:
    """How screens and exports show a default view checkpoint."""

    code: str
    label_text: str
    dataset_id: str
    starts_at: str
    null_ratio_text: str
    locale: str
    status_label: str


def to_default_view_checkpoint_view(item: DefaultViewCheckpoint) -> DefaultViewCheckpointView:
    return DefaultViewCheckpointView(
        code=item.code,
        label_text=item.label,
        dataset_id=item.dataset_id,
        starts_at=str(item.starts_at),
        null_ratio_text=format(item.null_ratio, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_default_view_checkpoint_views(items: list[DefaultViewCheckpoint]) -> list[DefaultViewCheckpointView]:
    views: list[DefaultViewCheckpointView] = []
    for item in items:
        views.append(to_default_view_checkpoint_view(item))
    return views


def sum_default_view_checkpoint_view(view: DefaultViewCheckpointView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_starts_at) + parsed_null_ratio


@dataclass
class DefaultViewCheckpointReport:
    """Totals of default view checkpoints by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_default_view_checkpoint_report(
    title: str,
    items: list[DefaultViewCheckpoint],
    clock: Clock,
) -> DefaultViewCheckpointReport:
    groups: dict[str, list[DefaultViewCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultViewCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return DefaultViewCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_view_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_view_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-view-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_view_checkpoint_code(code: str) -> str:
    """Puts a default view checkpoint code in its canonical DVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DVC-"):
        return clean
    return f"DVC-{clean.replace(' ', '-')}"


def default_view_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
