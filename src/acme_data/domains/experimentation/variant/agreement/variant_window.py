"""Variant windows: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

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


class VariantWindowStatus(StrEnum):
    """Where a variant window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class VariantWindow:
    """One variant window, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    archived: bool
    bytes_scanned: int
    margin: float
    ratio: float
    visible: bool
    retries: int
    column: str
    channel: str
    status: VariantWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: VariantWindowStatus) -> bool:
        match self.status:
            case VariantWindowStatus.CREATED:
                return next_ == VariantWindowStatus.VALIDATED or next_ == VariantWindowStatus.RETIRED
            case VariantWindowStatus.VALIDATED:
                return next_ == VariantWindowStatus.PUBLISHED or next_ == VariantWindowStatus.RETIRED
            case VariantWindowStatus.PUBLISHED:
                match next_:
                    case VariantWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'variant window'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_load(self) -> float:
        return round(float(self.retries) - self.ratio, 2)

    def copy(self) -> VariantWindow:
        return VariantWindow(
            code=self.code,
            title=self.title,
            tags=self.tags,
            archived=self.archived,
            bytes_scanned=self.bytes_scanned,
            margin=self.margin,
            ratio=self.ratio,
            visible=self.visible,
            retries=self.retries,
            column=self.column,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_variant_window(code: str, title: str) -> VariantWindow:
    """Starts a variant window in status created."""
    return VariantWindow(
        code=code,
        title=title,
        tags=[],
        archived=False,
        bytes_scanned=0,
        margin=0.0,
        ratio=0.0,
        visible=False,
        retries=0,
        column="",
        channel="",
        status=VariantWindowStatus.CREATED,
    )


class VariantWindowRule(Protocol):
    """A rule a variant window must pass. Check returns its problems, or none."""

    def check(self, item: VariantWindow) -> list[str]: ...


@dataclass
class VariantWindowAllowedColumnRule:
    allowed: list[str]

    def check(self, item: VariantWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is above maximum"]
        return []


@dataclass
class VariantWindowBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: VariantWindow) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantWindowCodePrefixRule:
    prefix: str

    def check(self, item: VariantWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantWindowRequiredCodeRule:
    message: str

    def check(self, item: VariantWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantWindowMarginRangeRule:
    min: float
    max: float

    def check(self, item: VariantWindow) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantWindowValidator:
    """Runs every rule of a variant window."""

    rules: list[VariantWindowRule]

    def validate(self, item: VariantWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_window_validator() -> VariantWindowValidator:
    return VariantWindowValidator(
        rules=[VariantWindowAllowedColumnRule(allowed=["scheduled", "strict", "tiered"]), VariantWindowBytesScannedRangeRule(min=32, max=3600), VariantWindowCodePrefixRule(prefix="X"), VariantWindowRequiredCodeRule(message="variant window needs an entry"), VariantWindowMarginRangeRule(min=6.7, max=1780.3)],
    )


class VariantWindowStore(Protocol):
    """Keeps variant windows by code."""

    def find(self, code: str) -> VariantWindow | None: ...

    def save(self, item: VariantWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantWindow]: ...


@dataclass
class MemoryVariantWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantWindow]
    order: list[str]

    def find(self, code: str) -> VariantWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantWindow) -> None:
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

    def list(self) -> list[VariantWindow]:
        out: list[VariantWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_window_store() -> VariantWindowStore:
    return MemoryVariantWindowStore(items={}, order=[])


@dataclass
class CachedVariantWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantWindowStore
    entries: dict[str, VariantWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantWindow]:
        return self.inner.list()


def new_cached_variant_window_store(inner: MemoryVariantWindowStore, ttl: int, clock: Clock) -> VariantWindowStore:
    return CachedVariantWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantWindowQuery:
    """Selects variant windows. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantWindow) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantWindow]) -> list[VariantWindow]:
        matched: list[VariantWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_windows(store: VariantWindowStore, query: VariantWindowQuery) -> list[VariantWindow]:
    return query.apply(store.list())


class VariantWindowModifier(Protocol):
    """One step of the variant window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantWindow, value: float) -> float: ...


@dataclass
class TieredVariantWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelVariantWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: VariantWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantWindowRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: VariantWindow, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentVariantWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantWindowEngine:
    """Runs the variant window steps in order and keeps a trace of each."""

    steps: list[VariantWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: VariantWindow) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[VariantWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_variant_window_engine() -> VariantWindowEngine:
    return VariantWindowEngine(
        steps=[TieredVariantWindowAdjuster(bounds=[6145.0, 8387.0, 9664.0], rates=[1.0, 1.12, 0.96]), ChannelVariantWindowAdjuster(factors={"online": 0.76, "east": 1.06}), VariantWindowRetriesOffsetAdjuster(weight=1.58), PercentVariantWindowAdjuster(percent=1.0)],
        trace=[],
        floor=1.8,
        ceiling=65037.6,
    )


@dataclass
class VariantWindowView:
    """How screens and exports show a variant window."""

    code: str
    title: str
    archived: str
    bytes_scanned: str
    margin: str
    ratio: str
    visible: str
    retries: str
    column: str
    channel: str
    status_label: str


def to_variant_window_view(item: VariantWindow) -> VariantWindowView:
    return VariantWindowView(
        code=item.code,
        title=item.title,
        archived=f"{item.archived}",
        bytes_scanned=str(item.bytes_scanned),
        margin=format(item.margin, ".2f"),
        ratio=format(item.ratio, ".2f"),
        visible=f"{item.visible}",
        retries=str(item.retries),
        column=item.column,
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_variant_window_views(items: list[VariantWindow]) -> list[VariantWindowView]:
    views: list[VariantWindowView] = []
    for item in items:
        views.append(to_variant_window_view(item))
    return views


def sum_variant_window_view(view: VariantWindowView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_margin = float(view.margin)
    parsed_ratio = float(view.ratio)
    return float(parsed_bytes_scanned) + parsed_margin + parsed_ratio


@dataclass
class VariantWindowReport:
    """Totals of variant windows by channel."""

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


def build_variant_window_report(title: str, items: list[VariantWindow], clock: Clock) -> VariantWindowReport:
    groups: dict[str, list[VariantWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[VariantWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return VariantWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class VariantWindowCoordinator:
    """Moves variant windows through their life cycle and keeps a journal of what it did."""

    store: VariantWindowStore
    validator: VariantWindowValidator
    clock: Clock
    journal: list[str]
    engine: VariantWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant window {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_variant_window_coordinator(store: VariantWindowStore, clock: Clock) -> VariantWindowCoordinator:
    return VariantWindowCoordinator(
        store=store,
        validator=default_variant_window_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_window_engine(),
    )


def variant_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_variant_window_code(code: str) -> str:
    """Puts a variant window code in its canonical VW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VW-"):
        return clean
    return f"VW-{clean.replace(' ', '-')}"


def classify_variant_window(score: float) -> str:
    """Names the band a variant window score falls in."""
    if score < 10.8:
        return "high"
    if score < 22.4:
        return "critical"
    if score < 72.6:
        return "ok"
    return "elevated"


def probe_variant_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
