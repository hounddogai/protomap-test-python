"""Weighted sync run windows: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedSyncRunWindowStatus(StrEnum):
    """Where a weighted sync run window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedSyncRunWindow:
    """One weighted sync run window, with what the planners need to act on it."""

    code: str
    label: str
    score: float
    model_id: str
    threshold: float
    description: str
    margin: float
    attempts: int
    channel: str
    tags: list[str]
    status: WeightedSyncRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedSyncRunWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedSyncRunWindowStatus) -> bool:
        match self.status:
            case WeightedSyncRunWindowStatus.CREATED:
                return next_ == WeightedSyncRunWindowStatus.PUBLISHED or next_ == WeightedSyncRunWindowStatus.RETIRED
            case WeightedSyncRunWindowStatus.VALIDATED:
                match next_:
                    case WeightedSyncRunWindowStatus.PUBLISHED | WeightedSyncRunWindowStatus.RETIRED:
                        return True
                return False
            case WeightedSyncRunWindowStatus.PUBLISHED:
                return next_ == WeightedSyncRunWindowStatus.RETIRED
        return False

    def move_to(self, next_: WeightedSyncRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted sync run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(float(self.attempts) + self.margin, 2)

    def copy(self) -> WeightedSyncRunWindow:
        return WeightedSyncRunWindow(
            code=self.code,
            label=self.label,
            score=self.score,
            model_id=self.model_id,
            threshold=self.threshold,
            description=self.description,
            margin=self.margin,
            attempts=self.attempts,
            channel=self.channel,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_sync_run_window(code: str, label: str) -> WeightedSyncRunWindow:
    """Starts a weighted sync run window in status created."""
    return WeightedSyncRunWindow(
        code=code,
        label=label,
        score=0.0,
        model_id="",
        threshold=0.0,
        description="",
        margin=0.0,
        attempts=0,
        channel="",
        tags=[],
        status=WeightedSyncRunWindowStatus.CREATED,
    )


class WeightedSyncRunWindowRule(Protocol):
    """A rule a weighted sync run window must pass. Check returns its problems, or none."""

    def check(self, item: WeightedSyncRunWindow) -> list[str]: ...


@dataclass
class WeightedSyncRunWindowRequiredDescriptionRule:
    message: str

    def check(self, item: WeightedSyncRunWindow) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedSyncRunWindowLabelLengthRule:
    max_length: int

    def check(self, item: WeightedSyncRunWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSyncRunWindowAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: WeightedSyncRunWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is out of range"]
        return []


@dataclass
class WeightedSyncRunWindowAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: WeightedSyncRunWindow) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class WeightedSyncRunWindowModelIdLengthRule:
    max_length: int

    def check(self, item: WeightedSyncRunWindow) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSyncRunWindowValidator:
    """Runs every rule of a weighted sync run window."""

    rules: list[WeightedSyncRunWindowRule]

    def validate(self, item: WeightedSyncRunWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedSyncRunWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedSyncRunWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_sync_run_window_validator() -> WeightedSyncRunWindowValidator:
    return WeightedSyncRunWindowValidator(
        rules=[WeightedSyncRunWindowRequiredDescriptionRule(message="weighted sync run window needs a value"), WeightedSyncRunWindowLabelLengthRule(max_length=16), WeightedSyncRunWindowAllowedModelIdRule(allowed=["scheduled", "weighted", "lenient"]), WeightedSyncRunWindowAttemptsRangeRule(min=64, max=1000), WeightedSyncRunWindowModelIdLengthRule(max_length=32)],
    )


class WeightedSyncRunWindowStore(Protocol):
    """Keeps weighted sync run windows by code."""

    def find(self, code: str) -> WeightedSyncRunWindow | None: ...

    def save(self, item: WeightedSyncRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedSyncRunWindow]: ...


@dataclass
class MemoryWeightedSyncRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedSyncRunWindow]
    order: list[str]

    def find(self, code: str) -> WeightedSyncRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedSyncRunWindow) -> None:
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

    def list(self) -> list[WeightedSyncRunWindow]:
        out: list[WeightedSyncRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_sync_run_window_store() -> WeightedSyncRunWindowStore:
    return MemoryWeightedSyncRunWindowStore(items={}, order=[])


@dataclass
class CachedWeightedSyncRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedSyncRunWindowStore
    entries: dict[str, WeightedSyncRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedSyncRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedSyncRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedSyncRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedSyncRunWindow]:
        return self.inner.list()


def new_cached_weighted_sync_run_window_store(
    inner: MemoryWeightedSyncRunWindowStore,
    ttl: int,
    clock: Clock,
) -> WeightedSyncRunWindowStore:
    return CachedWeightedSyncRunWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedSyncRunWindowQuery:
    """Selects weighted sync run windows. Empty fields match all."""

    channel: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedSyncRunWindow) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedSyncRunWindow]) -> list[WeightedSyncRunWindow]:
        matched: list[WeightedSyncRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_sync_run_windows(
    store: WeightedSyncRunWindowStore,
    query: WeightedSyncRunWindowQuery,
) -> list[WeightedSyncRunWindow]:
    return query.apply(store.list())


@dataclass
class WeightedSyncRunWindowView:
    """How screens and exports show a weighted sync run window."""

    code: str
    label: str
    score_text: str
    model_id_text: str
    threshold: str
    description: str
    margin_text: str
    attempts_text: str
    channel_text: str
    status_label: str


def to_weighted_sync_run_window_view(item: WeightedSyncRunWindow) -> WeightedSyncRunWindowView:
    return WeightedSyncRunWindowView(
        code=item.code,
        label=item.label,
        score_text=format(item.score, ".2f"),
        model_id_text=item.model_id,
        threshold=format(item.threshold, ".2f"),
        description=item.description,
        margin_text=format(item.margin, ".2f"),
        attempts_text=str(item.attempts),
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_sync_run_window_views(items: list[WeightedSyncRunWindow]) -> list[WeightedSyncRunWindowView]:
    views: list[WeightedSyncRunWindowView] = []
    for item in items:
        views.append(to_weighted_sync_run_window_view(item))
    return views


def sum_weighted_sync_run_window_view(view: WeightedSyncRunWindowView) -> float:
    parsed_score = float(view.score_text)
    parsed_threshold = float(view.threshold)
    parsed_margin = float(view.margin_text)
    return parsed_score + parsed_threshold + parsed_margin


@dataclass
class WeightedSyncRunWindowReport:
    """Totals of weighted sync run windows by channel."""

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


def build_weighted_sync_run_window_report(
    title: str,
    items: list[WeightedSyncRunWindow],
    clock: Clock,
) -> WeightedSyncRunWindowReport:
    groups: dict[str, list[WeightedSyncRunWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedSyncRunWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return WeightedSyncRunWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_sync_run_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_weighted_sync_run_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-sync-run-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_sync_run_window_code(code: str) -> str:
    """Puts a weighted sync run window code in its canonical WSRW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSRW-"):
        return clean
    return f"WSRW-{clean.replace(' ', '-')}"
