"""Lenient glossary term cycles: the record, its validation rules, stores, calculation, views, reports, and policies.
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
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientGlossaryTermCycleStatus(StrEnum):
    """Where a lenient glossary term cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientGlossaryTermCycle:
    """A lenient glossary term cycle as the glossary term team keeps it."""

    code: str
    label: str
    summary: str
    external_ref: str
    owner_team: str
    channel: str
    name: str
    created_at: int
    updated_at: int
    timezone: str
    source: str
    status: LenientGlossaryTermCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGlossaryTermCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientGlossaryTermCycleStatus) -> bool:
        match self.status:
            case LenientGlossaryTermCycleStatus.PLANNED:
                match next_:
                    case LenientGlossaryTermCycleStatus.IN_PROGRESS | LenientGlossaryTermCycleStatus.CANCELLED:
                        return True
                return False
            case LenientGlossaryTermCycleStatus.SCHEDULED:
                match next_:
                    case LenientGlossaryTermCycleStatus.CANCELLED:
                        return True
                return False
            case LenientGlossaryTermCycleStatus.IN_PROGRESS:
                return next_ == LenientGlossaryTermCycleStatus.COMPLETED
            case LenientGlossaryTermCycleStatus.COMPLETED:
                match next_:
                    case LenientGlossaryTermCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGlossaryTermCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient glossary term cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) - float(self.created_at), 2)

    def copy(self) -> LenientGlossaryTermCycle:
        return LenientGlossaryTermCycle(
            code=self.code,
            label=self.label,
            summary=self.summary,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            channel=self.channel,
            name=self.name,
            created_at=self.created_at,
            updated_at=self.updated_at,
            timezone=self.timezone,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_glossary_term_cycle(code: str, label: str) -> LenientGlossaryTermCycle:
    """Starts a lenient glossary term cycle in status planned."""
    return LenientGlossaryTermCycle(
        code=code,
        label=label,
        summary="",
        external_ref="",
        owner_team="",
        channel="",
        name="",
        created_at=0,
        updated_at=0,
        timezone="",
        source="",
        status=LenientGlossaryTermCycleStatus.PLANNED,
    )


class LenientGlossaryTermCycleRule(Protocol):
    """A rule a lenient glossary term cycle must pass. Check returns its problems, or none."""

    def check(self, item: LenientGlossaryTermCycle) -> list[str]: ...


@dataclass
class LenientGlossaryTermCycleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientGlossaryTermCycle) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientGlossaryTermCycleCodeLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermCycleRequiredLabelRule:
    message: str

    def check(self, item: LenientGlossaryTermCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGlossaryTermCycleLabelLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermCycleRequiredExternalRefRule:
    message: str

    def check(self, item: LenientGlossaryTermCycle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGlossaryTermCycleRequiredCodeRule:
    message: str

    def check(self, item: LenientGlossaryTermCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGlossaryTermCycleValidator:
    """Runs every rule of a lenient glossary term cycle."""

    rules: list[LenientGlossaryTermCycleRule]

    def validate(self, item: LenientGlossaryTermCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientGlossaryTermCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGlossaryTermCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_glossary_term_cycle_validator() -> LenientGlossaryTermCycleValidator:
    return LenientGlossaryTermCycleValidator(
        rules=[LenientGlossaryTermCycleUpdatedAtRangeRule(min=16, max=255), LenientGlossaryTermCycleCodeLengthRule(max_length=3600), LenientGlossaryTermCycleRequiredLabelRule(message="lenient glossary term cycle needs an entry"), LenientGlossaryTermCycleLabelLengthRule(max_length=255), LenientGlossaryTermCycleRequiredExternalRefRule(message="lenient glossary term cycle needs this field"), LenientGlossaryTermCycleRequiredCodeRule(message="lenient glossary term cycle needs this field")],
    )


class LenientGlossaryTermCycleStore(Protocol):
    """Keeps lenient glossary term cycles by code."""

    def find(self, code: str) -> LenientGlossaryTermCycle | None: ...

    def save(self, item: LenientGlossaryTermCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGlossaryTermCycle]: ...


@dataclass
class MemoryLenientGlossaryTermCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGlossaryTermCycle]
    order: list[str]

    def find(self, code: str) -> LenientGlossaryTermCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGlossaryTermCycle) -> None:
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

    def list(self) -> list[LenientGlossaryTermCycle]:
        out: list[LenientGlossaryTermCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_glossary_term_cycle_store() -> LenientGlossaryTermCycleStore:
    return MemoryLenientGlossaryTermCycleStore(items={}, order=[])


@dataclass
class CachedLenientGlossaryTermCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGlossaryTermCycleStore
    entries: dict[str, LenientGlossaryTermCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGlossaryTermCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGlossaryTermCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGlossaryTermCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGlossaryTermCycle]:
        return self.inner.list()


def new_cached_lenient_glossary_term_cycle_store(
    inner: MemoryLenientGlossaryTermCycleStore,
    ttl: int,
    clock: Clock,
) -> LenientGlossaryTermCycleStore:
    return CachedLenientGlossaryTermCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGlossaryTermCycleQuery:
    """Selects lenient glossary term cycles. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGlossaryTermCycle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGlossaryTermCycle]) -> list[LenientGlossaryTermCycle]:
        matched: list[LenientGlossaryTermCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_glossary_term_cycles(
    store: LenientGlossaryTermCycleStore,
    query: LenientGlossaryTermCycleQuery,
) -> list[LenientGlossaryTermCycle]:
    return query.apply(store.list())


class LenientGlossaryTermCycleAdjuster(Protocol):
    """One step of the lenient glossary term cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGlossaryTermCycle, value: float) -> float: ...


@dataclass
class CapLenientGlossaryTermCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientGlossaryTermCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientGlossaryTermCycleCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: LenientGlossaryTermCycle, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedLenientGlossaryTermCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientGlossaryTermCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientGlossaryTermCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientGlossaryTermCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientGlossaryTermCycleEngine:
    """Runs the lenient glossary term cycle steps in order and keeps a trace of each."""

    steps: list[LenientGlossaryTermCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientGlossaryTermCycle) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LenientGlossaryTermCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_glossary_term_cycle_engine(flags: Registry) -> LenientGlossaryTermCycleEngine:
    return LenientGlossaryTermCycleEngine(
        steps=[CapLenientGlossaryTermCycleAdjuster(cap=40200.0), LenientGlossaryTermCycleCreatedAtOffsetAdjuster(weight=0.87), FlaggedLenientGlossaryTermCycleAdjuster(flags=flags, flag="lenient-glossary-term-cycle-regional", percent=5.3), TieredLenientGlossaryTermCycleAdjuster(bounds=[4117.0, 4159.0, 5904.0], rates=[1.04, 0.94, 0.88])],
        trace=[],
        floor=2.4,
        ceiling=66149.7,
    )


@dataclass
class LenientGlossaryTermCycleView:
    """How screens and exports show a lenient glossary term cycle."""

    code: str
    label: str
    summary_text: str
    external_ref_text: str
    owner_team: str
    channel: str
    name: str
    created_at: str
    updated_at_text: str
    timezone_text: str
    source_text: str
    status_label: str


def to_lenient_glossary_term_cycle_view(item: LenientGlossaryTermCycle) -> LenientGlossaryTermCycleView:
    return LenientGlossaryTermCycleView(
        code=item.code,
        label=item.label,
        summary_text=item.summary,
        external_ref_text=item.external_ref,
        owner_team=item.owner_team,
        channel=item.channel,
        name=item.name,
        created_at=str(item.created_at),
        updated_at_text=str(item.updated_at),
        timezone_text=item.timezone,
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_glossary_term_cycle_views(
    items: list[LenientGlossaryTermCycle],
) -> list[LenientGlossaryTermCycleView]:
    views: list[LenientGlossaryTermCycleView] = []
    for item in items:
        views.append(to_lenient_glossary_term_cycle_view(item))
    return views


def sum_lenient_glossary_term_cycle_view(view: LenientGlossaryTermCycleView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_created_at) + float(parsed_updated_at)


@dataclass
class LenientGlossaryTermCycleReport:
    """Totals of lenient glossary term cycles by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_lenient_glossary_term_cycle_report(
    title: str,
    items: list[LenientGlossaryTermCycle],
    clock: Clock,
) -> LenientGlossaryTermCycleReport:
    groups: dict[str, list[LenientGlossaryTermCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientGlossaryTermCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return LenientGlossaryTermCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_lenient_glossary_term_cycle_code(code: str) -> str:
    """Puts a lenient glossary term cycle code in its canonical LGTC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGTC-"):
        return clean
    return f"LGTC-{clean.replace(' ', '-')}"


def lenient_glossary_term_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_lenient_glossary_term_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-glossary-term-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_glossary_term_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
