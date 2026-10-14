"""Global dead letter tiers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalDeadLetterTierStatus(StrEnum):
    """Where a global dead letter tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalDeadLetterTier:
    """The record of a global dead letter tier and its current status."""

    code: str
    label: str
    notes: str
    score: float
    summary: str
    created_at: int
    batch_size: int
    external_ref: str
    visible: bool
    freshness_hours: int
    status: GlobalDeadLetterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeadLetterTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeadLetterTierStatus) -> bool:
        match self.status:
            case GlobalDeadLetterTierStatus.REQUESTED:
                return next_ == GlobalDeadLetterTierStatus.REVOKED
            case GlobalDeadLetterTierStatus.GRANTED:
                return next_ == GlobalDeadLetterTierStatus.REVOKED or next_ == GlobalDeadLetterTierStatus.EXPIRED
            case GlobalDeadLetterTierStatus.REVOKED:
                match next_:
                    case GlobalDeadLetterTierStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeadLetterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dead letter tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(float(self.freshness_hours) + float(self.created_at), 2)

    def copy(self) -> GlobalDeadLetterTier:
        return GlobalDeadLetterTier(
            code=self.code,
            label=self.label,
            notes=self.notes,
            score=self.score,
            summary=self.summary,
            created_at=self.created_at,
            batch_size=self.batch_size,
            external_ref=self.external_ref,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_dead_letter_tier(code: str, label: str) -> GlobalDeadLetterTier:
    """Starts a global dead letter tier in status requested."""
    return GlobalDeadLetterTier(
        code=code,
        label=label,
        notes="",
        score=0.0,
        summary="",
        created_at=0,
        batch_size=0,
        external_ref="",
        visible=False,
        freshness_hours=0,
        status=GlobalDeadLetterTierStatus.REQUESTED,
    )


class GlobalDeadLetterTierRule(Protocol):
    """A rule a global dead letter tier must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeadLetterTier) -> list[str]: ...


@dataclass
class GlobalDeadLetterTierRequiredCodeRule:
    message: str

    def check(self, item: GlobalDeadLetterTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeadLetterTierScoreRangeRule:
    min: float
    max: float

    def check(self, item: GlobalDeadLetterTier) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class GlobalDeadLetterTierFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlobalDeadLetterTier) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalDeadLetterTierNotesLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterTier) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterTierSummaryLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterTier) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterTierCodeLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterTierValidator:
    """Runs every rule of a global dead letter tier."""

    rules: list[GlobalDeadLetterTierRule]

    def validate(self, item: GlobalDeadLetterTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalDeadLetterTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeadLetterTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dead_letter_tier_validator() -> GlobalDeadLetterTierValidator:
    return GlobalDeadLetterTierValidator(
        rules=[GlobalDeadLetterTierRequiredCodeRule(message="global dead letter tier needs an entry"), GlobalDeadLetterTierScoreRangeRule(min=4.4, max=1200.1), GlobalDeadLetterTierFreshnessHoursRangeRule(min=32, max=32), GlobalDeadLetterTierNotesLengthRule(max_length=80), GlobalDeadLetterTierSummaryLengthRule(max_length=120), GlobalDeadLetterTierCodeLengthRule(max_length=16)],
    )


class GlobalDeadLetterTierStore(Protocol):
    """Keeps global dead letter tiers by code."""

    def find(self, code: str) -> GlobalDeadLetterTier | None: ...

    def save(self, item: GlobalDeadLetterTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDeadLetterTier]: ...


@dataclass
class MemoryGlobalDeadLetterTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDeadLetterTier]
    order: list[str]

    def find(self, code: str) -> GlobalDeadLetterTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDeadLetterTier) -> None:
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

    def list(self) -> list[GlobalDeadLetterTier]:
        out: list[GlobalDeadLetterTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_dead_letter_tier_store() -> GlobalDeadLetterTierStore:
    return MemoryGlobalDeadLetterTierStore(items={}, order=[])


@dataclass
class CachedGlobalDeadLetterTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDeadLetterTierStore
    entries: dict[str, GlobalDeadLetterTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDeadLetterTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDeadLetterTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDeadLetterTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDeadLetterTier]:
        return self.inner.list()


def new_cached_global_dead_letter_tier_store(
    inner: MemoryGlobalDeadLetterTierStore,
    ttl: int,
    clock: Clock,
) -> GlobalDeadLetterTierStore:
    return CachedGlobalDeadLetterTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDeadLetterTierQuery:
    """Selects global dead letter tiers. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDeadLetterTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDeadLetterTier]) -> list[GlobalDeadLetterTier]:
        matched: list[GlobalDeadLetterTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_dead_letter_tiers(
    store: GlobalDeadLetterTierStore,
    query: GlobalDeadLetterTierQuery,
) -> list[GlobalDeadLetterTier]:
    return query.apply(store.list())


class GlobalDeadLetterTierModifier(Protocol):
    """One step of the global dead letter tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeadLetterTier, value: float) -> float: ...


@dataclass
class MinimumGlobalDeadLetterTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalDeadLetterTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlobalDeadLetterTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalDeadLetterTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelGlobalDeadLetterTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalDeadLetterTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalDeadLetterTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalDeadLetterTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalDeadLetterTierEngine:
    """Runs the global dead letter tier steps in order and keeps a trace of each."""

    steps: list[GlobalDeadLetterTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalDeadLetterTier) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalDeadLetterTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_dead_letter_tier_engine(flags: Registry) -> GlobalDeadLetterTierEngine:
    return GlobalDeadLetterTierEngine(
        steps=[MinimumGlobalDeadLetterTierAdjuster(minimum=24.5), TieredGlobalDeadLetterTierAdjuster(bounds=[1849.0, 3806.0, 6884.0], rates=[1.02, 0.94, 0.84]), LabelGlobalDeadLetterTierAdjuster(factors={"retail": 0.7, "east": 1.39}), FlaggedGlobalDeadLetterTierAdjuster(flags=flags, flag="global-dead-letter-tier-tiered", percent=-1.0)],
        trace=[],
        floor=1.2,
        ceiling=11270.5,
    )


@dataclass
class GlobalDeadLetterTierView:
    """How screens and exports show a global dead letter tier."""

    code: str
    label: str
    notes: str
    score: str
    summary_text: str
    created_at: str
    batch_size: str
    external_ref: str
    visible: str
    freshness_hours: str
    status_label: str


def to_global_dead_letter_tier_view(item: GlobalDeadLetterTier) -> GlobalDeadLetterTierView:
    return GlobalDeadLetterTierView(
        code=truncate(item.code, 120),
        label=item.label,
        notes=item.notes,
        score=format(item.score, ".2f"),
        summary_text=truncate(item.summary, 120),
        created_at=str(item.created_at),
        batch_size=str(item.batch_size),
        external_ref=truncate(item.external_ref, 120),
        visible=f"{item.visible}",
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_global_dead_letter_tier_views(items: list[GlobalDeadLetterTier]) -> list[GlobalDeadLetterTierView]:
    views: list[GlobalDeadLetterTierView] = []
    for item in items:
        views.append(to_global_dead_letter_tier_view(item))
    return views


def sum_global_dead_letter_tier_view(view: GlobalDeadLetterTierView) -> float:
    parsed_score = float(view.score)
    parsed_created_at = int(view.created_at)
    parsed_batch_size = int(view.batch_size)
    return parsed_score + float(parsed_created_at) + float(parsed_batch_size)


@dataclass
class GlobalDeadLetterTierReport:
    """Totals of global dead letter tiers by label."""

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


def build_global_dead_letter_tier_report(
    title: str,
    items: list[GlobalDeadLetterTier],
    clock: Clock,
) -> GlobalDeadLetterTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalDeadLetterTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_dead_letter_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94529.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94529.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_dead_letter_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_global_dead_letter_tier_code(code: str) -> str:
    """Puts a global dead letter tier code in its canonical GDLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GDLT-"):
        return clean
    return f"GDLT-{clean.replace(' ', '-')}"
