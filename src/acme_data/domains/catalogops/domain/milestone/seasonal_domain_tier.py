"""Seasonal domain tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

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


class SeasonalDomainTierStatus(StrEnum):
    """Where a seasonal domain tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalDomainTier:
    """One seasonal domain tier, with what the planners need to act on it."""

    code: str
    name: str
    revision: int
    weight: float
    duration_minutes: int
    status: SeasonalDomainTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDomainTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDomainTierStatus) -> bool:
        match self.status:
            case SeasonalDomainTierStatus.NEW:
                return next_ == SeasonalDomainTierStatus.DONE
            case SeasonalDomainTierStatus.QUEUED:
                match next_:
                    case SeasonalDomainTierStatus.DONE | SeasonalDomainTierStatus.FAILED:
                        return True
                return False
            case SeasonalDomainTierStatus.RUNNING:
                return next_ == SeasonalDomainTierStatus.DONE
            case SeasonalDomainTierStatus.DONE:
                return next_ == SeasonalDomainTierStatus.FAILED
        return False

    def move_to(self, next_: SeasonalDomainTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal domain tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'seasonal domain tier'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.revision) - float(self.duration_minutes), 2)

    def copy(self) -> SeasonalDomainTier:
        return SeasonalDomainTier(
            code=self.code,
            name=self.name,
            revision=self.revision,
            weight=self.weight,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_domain_tier(code: str, name: str) -> SeasonalDomainTier:
    """Starts a seasonal domain tier in status new."""
    return SeasonalDomainTier(
        code=code,
        name=name,
        revision=0,
        weight=0.0,
        duration_minutes=0,
        status=SeasonalDomainTierStatus.NEW,
    )


class SeasonalDomainTierRule(Protocol):
    """A rule a seasonal domain tier must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDomainTier) -> list[str]: ...


@dataclass
class SeasonalDomainTierNameLengthRule:
    max_length: int

    def check(self, item: SeasonalDomainTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDomainTierDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDomainTier) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDomainTierWeightRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDomainTier) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDomainTierCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalDomainTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDomainTierCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalDomainTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalDomainTierValidator:
    """Runs every rule of a seasonal domain tier."""

    rules: list[SeasonalDomainTierRule]

    def validate(self, item: SeasonalDomainTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDomainTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDomainTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_domain_tier_validator() -> SeasonalDomainTierValidator:
    return SeasonalDomainTierValidator(
        rules=[SeasonalDomainTierNameLengthRule(max_length=32), SeasonalDomainTierDurationMinutesRangeRule(min=255, max=1000), SeasonalDomainTierWeightRangeRule(min=0.9, max=4642.0), SeasonalDomainTierCodeLengthRule(max_length=16), SeasonalDomainTierCodePrefixRule(prefix="OPS")],
    )


class SeasonalDomainTierStore(Protocol):
    """Keeps seasonal domain tiers by code."""

    def find(self, code: str) -> SeasonalDomainTier | None: ...

    def save(self, item: SeasonalDomainTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDomainTier]: ...


@dataclass
class MemorySeasonalDomainTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDomainTier]
    order: list[str]

    def find(self, code: str) -> SeasonalDomainTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDomainTier) -> None:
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

    def list(self) -> list[SeasonalDomainTier]:
        out: list[SeasonalDomainTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_domain_tier_store() -> SeasonalDomainTierStore:
    return MemorySeasonalDomainTierStore(items={}, order=[])


@dataclass
class CachedSeasonalDomainTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDomainTierStore
    entries: dict[str, SeasonalDomainTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDomainTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDomainTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDomainTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDomainTier]:
        return self.inner.list()


def new_cached_seasonal_domain_tier_store(
    inner: MemorySeasonalDomainTierStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDomainTierStore:
    return CachedSeasonalDomainTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDomainTierQuery:
    """Selects seasonal domain tiers. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDomainTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDomainTier]) -> list[SeasonalDomainTier]:
        matched: list[SeasonalDomainTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_domain_tiers(
    store: SeasonalDomainTierStore,
    query: SeasonalDomainTierQuery,
) -> list[SeasonalDomainTier]:
    return query.apply(store.list())


class SeasonalDomainTierStep(Protocol):
    """One step of the seasonal domain tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDomainTier, value: float) -> float: ...


@dataclass
class NameSeasonalDomainTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalDomainTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalDomainTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalDomainTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalDomainTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalDomainTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalDomainTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalDomainTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalDomainTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalDomainTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSeasonalDomainTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDomainTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalDomainTierEngine:
    """Runs the seasonal domain tier steps in order and keeps a trace of each."""

    steps: list[SeasonalDomainTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalDomainTier) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[SeasonalDomainTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_domain_tier_engine(flags: Registry) -> SeasonalDomainTierEngine:
    return SeasonalDomainTierEngine(
        steps=[NameSeasonalDomainTierAdjuster(factors={"south": 0.77}), MinimumSeasonalDomainTierAdjuster(minimum=24.7), CapSeasonalDomainTierAdjuster(cap=30764.0), FlaggedSeasonalDomainTierAdjuster(flags=flags, flag="seasonal-domain-tier-tiered", percent=1.3), RoundingSeasonalDomainTierAdjuster(step=0.5), TieredSeasonalDomainTierAdjuster(bounds=[5177.0, 7206.0], rates=[1.13, 0.91])],
        trace=[],
        floor=1.8,
        ceiling=46784.7,
    )


@dataclass
class SeasonalDomainTierView:
    """How screens and exports show a seasonal domain tier."""

    code: str
    name_text: str
    revision: str
    weight_text: str
    duration_minutes_text: str
    status_label: str


def to_seasonal_domain_tier_view(item: SeasonalDomainTier) -> SeasonalDomainTierView:
    return SeasonalDomainTierView(
        code=item.code,
        name_text=item.name,
        revision=str(item.revision),
        weight_text=format(item.weight, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_domain_tier_views(items: list[SeasonalDomainTier]) -> list[SeasonalDomainTierView]:
    views: list[SeasonalDomainTierView] = []
    for item in items:
        views.append(to_seasonal_domain_tier_view(item))
    return views


def sum_seasonal_domain_tier_view(view: SeasonalDomainTierView) -> float:
    parsed_revision = int(view.revision)
    parsed_weight = float(view.weight_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_revision) + parsed_weight + float(parsed_duration_minutes)


@dataclass
class SeasonalDomainTierReport:
    """Totals of seasonal domain tiers by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_domain_tier_report(
    title: str,
    items: list[SeasonalDomainTier],
    clock: Clock,
) -> SeasonalDomainTierReport:
    groups: dict[str, list[SeasonalDomainTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalDomainTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return SeasonalDomainTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalDomainTierWorkflow:
    """Moves seasonal domain tiers through their life cycle and keeps a journal of what it did."""

    store: SeasonalDomainTierStore
    validator: SeasonalDomainTierValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalDomainTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal domain tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalDomainTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal domain tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalDomainTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal domain tier {code} not found")
        result = self.engine.run(item)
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


def new_seasonal_domain_tier_workflow(
    store: SeasonalDomainTierStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalDomainTierWorkflow:
    return SeasonalDomainTierWorkflow(
        store=store,
        validator=default_seasonal_domain_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_domain_tier_engine(flags),
    )


def seasonal_domain_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def seasonal_domain_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97062.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97062.0:
            break
        spent += amount
        accepted += 1
    return accepted
