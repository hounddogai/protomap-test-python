"""Purpose tiers: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.group.access_request_checkpoint import (
    access_request_checkpoint_weight,
)
from acme_data.domains.governance.access_request.group.access_request_ledger import AccessRequestLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeTierStatus(StrEnum):
    """Where a purpose tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PurposeTier:
    """A purpose tier as the purpose team keeps it."""

    code: str
    title: str
    null_ratio: float
    margin: float
    reviewer: str
    locale: str
    rate: float
    status: PurposeTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeTierStatus) -> bool:
        match self.status:
            case PurposeTierStatus.CREATED:
                match next_:
                    case PurposeTierStatus.VALIDATED:
                        return True
                return False
            case PurposeTierStatus.VALIDATED:
                match next_:
                    case PurposeTierStatus.PUBLISHED:
                        return True
                return False
            case PurposeTierStatus.PUBLISHED:
                return next_ == PurposeTierStatus.RETIRED
        return False

    def move_to(self, next_: PurposeTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(self.rate * self.null_ratio, 2)

    def copy(self) -> PurposeTier:
        return PurposeTier(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            margin=self.margin,
            reviewer=self.reviewer,
            locale=self.locale,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_purpose_tier(code: str, title: str) -> PurposeTier:
    """Starts a purpose tier in status created."""
    return PurposeTier(
        code=code,
        title=title,
        null_ratio=0.0,
        margin=0.0,
        reviewer="",
        locale="",
        rate=0.0,
        status=PurposeTierStatus.CREATED,
    )


class PurposeTierRule(Protocol):
    """A rule a purpose tier must pass. Check returns its problems, or none."""

    def check(self, item: PurposeTier) -> list[str]: ...


@dataclass
class PurposeTierRequiredReviewerRule:
    message: str

    def check(self, item: PurposeTier) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeTierRateRangeRule:
    min: float
    max: float

    def check(self, item: PurposeTier) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeTierNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PurposeTier) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class PurposeTierRequiredTitleRule:
    message: str

    def check(self, item: PurposeTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeTierRequiredCodeRule:
    message: str

    def check(self, item: PurposeTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeTierMarginRangeRule:
    min: float
    max: float

    def check(self, item: PurposeTier) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class PurposeTierValidator:
    """Runs every rule of a purpose tier."""

    rules: list[PurposeTierRule]

    def validate(self, item: PurposeTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_tier_validator() -> PurposeTierValidator:
    return PurposeTierValidator(
        rules=[PurposeTierRequiredReviewerRule(message="purpose tier needs a value"), PurposeTierRateRangeRule(min=5.1, max=923.4), PurposeTierNullRatioRangeRule(min=5.5, max=1294.6), PurposeTierRequiredTitleRule(message="purpose tier needs a value"), PurposeTierRequiredCodeRule(message="purpose tier needs this field"), PurposeTierMarginRangeRule(min=7.3, max=3669.4)],
    )


class PurposeTierStore(Protocol):
    """Keeps purpose tiers by code."""

    def find(self, code: str) -> PurposeTier | None: ...

    def save(self, item: PurposeTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeTier]: ...


@dataclass
class MemoryPurposeTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeTier]
    order: list[str]

    def find(self, code: str) -> PurposeTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeTier) -> None:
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

    def list(self) -> list[PurposeTier]:
        out: list[PurposeTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_tier_store() -> PurposeTierStore:
    return MemoryPurposeTierStore(items={}, order=[])


@dataclass
class CachedPurposeTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeTierStore
    entries: dict[str, PurposeTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeTier]:
        return self.inner.list()


def new_cached_purpose_tier_store(inner: MemoryPurposeTierStore, ttl: int, clock: Clock) -> PurposeTierStore:
    return CachedPurposeTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeTierQuery:
    """Selects purpose tiers. Empty fields match all."""

    locale: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeTier) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeTier]) -> list[PurposeTier]:
        matched: list[PurposeTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_tiers(store: PurposeTierStore, query: PurposeTierQuery) -> list[PurposeTier]:
    return query.apply(store.list())


class PurposeTierAdjuster(Protocol):
    """One step of the purpose tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeTier, value: float) -> float: ...


@dataclass
class RoundingPurposeTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPurposeTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPurposeTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPurposeTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocalePurposeTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PurposeTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPurposeTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeTierEngine:
    """Runs the purpose tier steps in order and keeps a trace of each."""

    steps: list[PurposeTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PurposeTier) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[PurposeTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_purpose_tier_engine(flags: Registry) -> PurposeTierEngine:
    return PurposeTierEngine(
        steps=[RoundingPurposeTierAdjuster(step=5.0), PercentPurposeTierAdjuster(percent=15.8), CapPurposeTierAdjuster(cap=35972.0), TieredPurposeTierAdjuster(bounds=[1400.0, 2405.0, 3170.0, 7185.0], rates=[0.87, 0.9, 1.11, 1.07]), LocalePurposeTierAdjuster(factors={"online": 1.36, "south": 1.38}), FlaggedPurposeTierAdjuster(flags=flags, flag="purpose-tier-global", percent=4.9)],
        trace=[],
        floor=2.5,
        ceiling=99438.7,
    )


@dataclass
class PurposeTierView:
    """How screens and exports show a purpose tier."""

    code: str
    title_text: str
    null_ratio: str
    margin: str
    reviewer: str
    locale: str
    rate: str
    status_label: str


def to_purpose_tier_view(item: PurposeTier) -> PurposeTierView:
    return PurposeTierView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 64),
        null_ratio=format(item.null_ratio, ".2f"),
        margin=format(item.margin, ".2f"),
        reviewer=item.reviewer,
        locale=item.locale,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_tier_views(items: list[PurposeTier]) -> list[PurposeTierView]:
    views: list[PurposeTierView] = []
    for item in items:
        views.append(to_purpose_tier_view(item))
    return views


def sum_purpose_tier_view(view: PurposeTierView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_margin = float(view.margin)
    parsed_rate = float(view.rate)
    return parsed_null_ratio + parsed_margin + parsed_rate


@dataclass
class PurposeTierReport:
    """Totals of purpose tiers by locale."""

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


def build_purpose_tier_report(title: str, items: list[PurposeTier], clock: Clock) -> PurposeTierReport:
    groups: dict[str, list[PurposeTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PurposeTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeTierManager:
    """Moves purpose tiers through their life cycle and keeps a journal of what it did."""

    store: PurposeTierStore
    validator: PurposeTierValidator
    clock: Clock
    journal: list[str]
    engine: PurposeTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeTierStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeTierStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose tier {code} not found")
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


def new_purpose_tier_manager(store: PurposeTierStore, clock: Clock, flags: Registry) -> PurposeTierManager:
    return PurposeTierManager(
        store=store,
        validator=default_purpose_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_tier_engine(flags),
    )


def purpose_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def purpose_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_access_request_ledgers_for_tier(items: list[AccessRequestLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_purpose_tiers_from_ledger(items: list[AccessRequestLedger]) -> list[PurposeTier]:
    out: list[PurposeTier] = []
    for item in items:
        derived = new_purpose_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_purpose_tier(item: PurposeTier) -> float:
    return access_request_checkpoint_weight(9, True)
