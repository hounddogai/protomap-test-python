"""Lenient view targets: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientViewTargetStatus(StrEnum):
    """Where a lenient view target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientViewTarget:
    """A lenient view target as the view team keeps it."""

    code: str
    title: str
    region: str
    margin: float
    threshold: float
    batch_size: int
    ceiling: float
    status: LenientViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientViewTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientViewTargetStatus) -> bool:
        match self.status:
            case LenientViewTargetStatus.PLANNED:
                return next_ == LenientViewTargetStatus.IN_PROGRESS or next_ == LenientViewTargetStatus.CANCELLED
            case LenientViewTargetStatus.SCHEDULED:
                return next_ == LenientViewTargetStatus.IN_PROGRESS or next_ == LenientViewTargetStatus.CANCELLED
            case LenientViewTargetStatus.IN_PROGRESS:
                return next_ == LenientViewTargetStatus.COMPLETED or next_ == LenientViewTargetStatus.CANCELLED
            case LenientViewTargetStatus.COMPLETED:
                match next_:
                    case LenientViewTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient view target'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.ceiling + self.margin, 2)

    def copy(self) -> LenientViewTarget:
        return LenientViewTarget(
            code=self.code,
            title=self.title,
            region=self.region,
            margin=self.margin,
            threshold=self.threshold,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_view_target(code: str, title: str) -> LenientViewTarget:
    """Starts a lenient view target in status planned."""
    return LenientViewTarget(
        code=code,
        title=title,
        region="",
        margin=0.0,
        threshold=0.0,
        batch_size=0,
        ceiling=0.0,
        status=LenientViewTargetStatus.PLANNED,
    )


class LenientViewTargetRule(Protocol):
    """A rule a lenient view target must pass. Check returns its problems, or none."""

    def check(self, item: LenientViewTarget) -> list[str]: ...


@dataclass
class LenientViewTargetRequiredTitleRule:
    message: str

    def check(self, item: LenientViewTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewTargetTitleLengthRule:
    max_length: int

    def check(self, item: LenientViewTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientViewTargetRegionLengthRule:
    max_length: int

    def check(self, item: LenientViewTarget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientViewTargetValidator:
    """Runs every rule of a lenient view target."""

    rules: list[LenientViewTargetRule]

    def validate(self, item: LenientViewTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientViewTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientViewTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_view_target_validator() -> LenientViewTargetValidator:
    return LenientViewTargetValidator(
        rules=[LenientViewTargetRequiredTitleRule(message="lenient view target needs a value"), LenientViewTargetTitleLengthRule(max_length=3600), LenientViewTargetRegionLengthRule(max_length=64)],
    )


class LenientViewTargetStore(Protocol):
    """Keeps lenient view targets by code."""

    def find(self, code: str) -> LenientViewTarget | None: ...

    def save(self, item: LenientViewTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientViewTarget]: ...


@dataclass
class MemoryLenientViewTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientViewTarget]
    order: list[str]

    def find(self, code: str) -> LenientViewTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientViewTarget) -> None:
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

    def list(self) -> list[LenientViewTarget]:
        out: list[LenientViewTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_view_target_store() -> LenientViewTargetStore:
    return MemoryLenientViewTargetStore(items={}, order=[])


@dataclass
class CachedLenientViewTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientViewTargetStore
    entries: dict[str, LenientViewTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientViewTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientViewTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientViewTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientViewTarget]:
        return self.inner.list()


def new_cached_lenient_view_target_store(
    inner: MemoryLenientViewTargetStore,
    ttl: int,
    clock: Clock,
) -> LenientViewTargetStore:
    return CachedLenientViewTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LenientViewTargetQuery:
    """Selects lenient view targets. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientViewTarget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientViewTarget]) -> list[LenientViewTarget]:
        matched: list[LenientViewTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_view_targets(
    store: LenientViewTargetStore,
    query: LenientViewTargetQuery,
) -> list[LenientViewTarget]:
    return query.apply(store.list())


class LenientViewTargetAdjuster(Protocol):
    """One step of the lenient view target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientViewTarget, value: float) -> float: ...


@dataclass
class PercentLenientViewTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientViewTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientViewTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientViewTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientViewTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientViewTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientViewTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientViewTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientViewTargetEngine:
    """Runs the lenient view target steps in order and keeps a trace of each."""

    steps: list[LenientViewTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientViewTarget) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[LenientViewTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_view_target_engine(flags: Registry) -> LenientViewTargetEngine:
    return LenientViewTargetEngine(
        steps=[PercentLenientViewTargetAdjuster(percent=11.9), MinimumLenientViewTargetAdjuster(minimum=9.0), FlaggedLenientViewTargetAdjuster(flags=flags, flag="lenient-view-target-adaptive", percent=6.1), RoundingLenientViewTargetAdjuster(step=0.5)],
        trace=[],
        floor=0.4,
        ceiling=77123.3,
    )


@dataclass
class LenientViewTargetView:
    """How screens and exports show a lenient view target."""

    code: str
    title: str
    region_text: str
    margin: str
    threshold: str
    batch_size: str
    ceiling: str
    status_label: str


def to_lenient_view_target_view(item: LenientViewTarget) -> LenientViewTargetView:
    return LenientViewTargetView(
        code=truncate(item.code, 80),
        title=item.title,
        region_text=item.region,
        margin=format(item.margin, ".2f"),
        threshold=format(item.threshold, ".2f"),
        batch_size=str(item.batch_size),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_view_target_views(items: list[LenientViewTarget]) -> list[LenientViewTargetView]:
    views: list[LenientViewTargetView] = []
    for item in items:
        views.append(to_lenient_view_target_view(item))
    return views


def sum_lenient_view_target_view(view: LenientViewTargetView) -> float:
    parsed_margin = float(view.margin)
    parsed_threshold = float(view.threshold)
    parsed_batch_size = int(view.batch_size)
    return parsed_margin + parsed_threshold + float(parsed_batch_size)


@dataclass
class LenientViewTargetReport:
    """Totals of lenient view targets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_lenient_view_target_report(
    title: str,
    items: list[LenientViewTarget],
    clock: Clock,
) -> LenientViewTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return LenientViewTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientViewTargetService:
    """Moves lenient view targets through their life cycle and keeps a journal of what it did."""

    store: LenientViewTargetStore
    validator: LenientViewTargetValidator
    clock: Clock
    journal: list[str]
    engine: LenientViewTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient view target {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientViewTargetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient view target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientViewTargetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient view target {code} not found")
        result = self.engine.price(item)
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


def new_lenient_view_target_service(
    store: LenientViewTargetStore,
    clock: Clock,
    flags: Registry,
) -> LenientViewTargetService:
    return LenientViewTargetService(
        store=store,
        validator=default_lenient_view_target_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_view_target_engine(flags),
    )


def lenient_view_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_lenient_view_target_code(code: str) -> str:
    """Puts a lenient view target code in its canonical LVT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LVT-"):
        return clean
    return f"LVT-{clean.replace(' ', '-')}"
