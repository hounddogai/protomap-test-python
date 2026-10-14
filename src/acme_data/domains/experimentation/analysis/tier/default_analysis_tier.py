"""Default analysis tiers: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultAnalysisTierStatus(StrEnum):
    """Where a default analysis tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultAnalysisTier:
    """A default analysis tier. Its code is unique within a tenant."""

    code: str
    label: str
    region: str
    discount: float
    window_days: int
    status: DefaultAnalysisTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAnalysisTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultAnalysisTierStatus) -> bool:
        match self.status:
            case DefaultAnalysisTierStatus.CREATED:
                return next_ == DefaultAnalysisTierStatus.VALIDATED or next_ == DefaultAnalysisTierStatus.RETIRED
            case DefaultAnalysisTierStatus.VALIDATED:
                return next_ == DefaultAnalysisTierStatus.PUBLISHED or next_ == DefaultAnalysisTierStatus.RETIRED
            case DefaultAnalysisTierStatus.PUBLISHED:
                return next_ == DefaultAnalysisTierStatus.RETIRED
        return False

    def move_to(self, next_: DefaultAnalysisTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default analysis tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_volume(self) -> float:
        return round(self.discount + float(self.window_days), 2)

    def copy(self) -> DefaultAnalysisTier:
        return DefaultAnalysisTier(
            code=self.code,
            label=self.label,
            region=self.region,
            discount=self.discount,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_analysis_tier(code: str, label: str) -> DefaultAnalysisTier:
    """Starts a default analysis tier in status created."""
    return DefaultAnalysisTier(
        code=code,
        label=label,
        region="",
        discount=0.0,
        window_days=0,
        status=DefaultAnalysisTierStatus.CREATED,
    )


class DefaultAnalysisTierRule(Protocol):
    """A rule a default analysis tier must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAnalysisTier) -> list[str]: ...


@dataclass
class DefaultAnalysisTierRequiredRegionRule:
    message: str

    def check(self, item: DefaultAnalysisTier) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAnalysisTierLabelLengthRule:
    max_length: int

    def check(self, item: DefaultAnalysisTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAnalysisTierRequiredLabelRule:
    message: str

    def check(self, item: DefaultAnalysisTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAnalysisTierCodeLengthRule:
    max_length: int

    def check(self, item: DefaultAnalysisTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAnalysisTierValidator:
    """Runs every rule of a default analysis tier."""

    rules: list[DefaultAnalysisTierRule]

    def validate(self, item: DefaultAnalysisTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultAnalysisTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAnalysisTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_analysis_tier_validator() -> DefaultAnalysisTierValidator:
    return DefaultAnalysisTierValidator(
        rules=[DefaultAnalysisTierRequiredRegionRule(message="default analysis tier needs a value"), DefaultAnalysisTierLabelLengthRule(max_length=3600), DefaultAnalysisTierRequiredLabelRule(message="default analysis tier needs a value"), DefaultAnalysisTierCodeLengthRule(max_length=1000)],
    )


class DefaultAnalysisTierStore(Protocol):
    """Keeps default analysis tiers by code."""

    def find(self, code: str) -> DefaultAnalysisTier | None: ...

    def save(self, item: DefaultAnalysisTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAnalysisTier]: ...


@dataclass
class MemoryDefaultAnalysisTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAnalysisTier]
    order: list[str]

    def find(self, code: str) -> DefaultAnalysisTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAnalysisTier) -> None:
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

    def list(self) -> list[DefaultAnalysisTier]:
        out: list[DefaultAnalysisTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_analysis_tier_store() -> DefaultAnalysisTierStore:
    return MemoryDefaultAnalysisTierStore(items={}, order=[])


@dataclass
class CachedDefaultAnalysisTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAnalysisTierStore
    entries: dict[str, DefaultAnalysisTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAnalysisTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAnalysisTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAnalysisTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAnalysisTier]:
        return self.inner.list()


def new_cached_default_analysis_tier_store(
    inner: MemoryDefaultAnalysisTierStore,
    ttl: int,
    clock: Clock,
) -> DefaultAnalysisTierStore:
    return CachedDefaultAnalysisTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAnalysisTierQuery:
    """Selects default analysis tiers. Empty fields match all."""

    region: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAnalysisTier) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAnalysisTier]) -> list[DefaultAnalysisTier]:
        matched: list[DefaultAnalysisTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_analysis_tiers(
    store: DefaultAnalysisTierStore,
    query: DefaultAnalysisTierQuery,
) -> list[DefaultAnalysisTier]:
    return query.apply(store.list())


class DefaultAnalysisTierAdjuster(Protocol):
    """One step of the default analysis tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultAnalysisTier, value: float) -> float: ...


@dataclass
class PercentDefaultAnalysisTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultAnalysisTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultAnalysisTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultAnalysisTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultAnalysisTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultAnalysisTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionDefaultAnalysisTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DefaultAnalysisTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultAnalysisTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultAnalysisTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultAnalysisTierEngine:
    """Runs the default analysis tier steps in order and keeps a trace of each."""

    steps: list[DefaultAnalysisTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultAnalysisTier) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[DefaultAnalysisTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_analysis_tier_engine(flags: Registry) -> DefaultAnalysisTierEngine:
    return DefaultAnalysisTierEngine(
        steps=[PercentDefaultAnalysisTierAdjuster(percent=0.9), FlaggedDefaultAnalysisTierAdjuster(flags=flags, flag="default-analysis-tier-primary", percent=-4.4), RoundingDefaultAnalysisTierAdjuster(step=5.0), RegionDefaultAnalysisTierAdjuster(factors={"central": 0.98, "east": 0.86}), CapDefaultAnalysisTierAdjuster(cap=28905.0)],
        trace=[],
        floor=0.2,
        ceiling=65363.0,
    )


@dataclass
class DefaultAnalysisTierReport:
    """Totals of default analysis tiers by region."""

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


def build_default_analysis_tier_report(
    title: str,
    items: list[DefaultAnalysisTier],
    clock: Clock,
) -> DefaultAnalysisTierReport:
    groups: dict[str, list[DefaultAnalysisTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultAnalysisTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return DefaultAnalysisTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_analysis_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_default_analysis_tier_code(code: str) -> str:
    """Puts a default analysis tier code in its canonical DAT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DAT-"):
        return clean
    return f"DAT-{clean.replace(' ', '-')}"


def default_analysis_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75995.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75995.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_analysis_tier(score: float) -> str:
    """Names the band a default analysis tier score falls in."""
    if score < 22.2:
        return "ok"
    if score < 47.6:
        return "minimal"
    if score < 61.0:
        return "critical"
    return "elevated"
