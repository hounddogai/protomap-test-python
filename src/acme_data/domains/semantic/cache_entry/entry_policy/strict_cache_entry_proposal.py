"""Strict cache entry proposals: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictCacheEntryProposalStatus(StrEnum):
    """Where a strict cache entry proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictCacheEntryProposal:
    """One strict cache entry proposal, with what the planners need to act on it."""

    code: str
    title: str
    active: bool
    margin: float
    retries: int
    ceiling: float
    notes: str
    watermark: int
    threshold: float
    ratio: float
    region: str
    status: StrictCacheEntryProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCacheEntryProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictCacheEntryProposalStatus) -> bool:
        match self.status:
            case StrictCacheEntryProposalStatus.IDLE:
                return next_ == StrictCacheEntryProposalStatus.WARMING or next_ == StrictCacheEntryProposalStatus.READY
            case StrictCacheEntryProposalStatus.WARMING:
                return next_ == StrictCacheEntryProposalStatus.DRAINING or next_ == StrictCacheEntryProposalStatus.STOPPED
            case StrictCacheEntryProposalStatus.READY:
                match next_:
                    case StrictCacheEntryProposalStatus.STOPPED:
                        return True
                return False
            case StrictCacheEntryProposalStatus.DRAINING:
                return next_ == StrictCacheEntryProposalStatus.STOPPED
        return False

    def move_to(self, next_: StrictCacheEntryProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cache entry proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict cache entry proposal'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.retries) - float(self.watermark), 2)

    def copy(self) -> StrictCacheEntryProposal:
        return StrictCacheEntryProposal(
            code=self.code,
            title=self.title,
            active=self.active,
            margin=self.margin,
            retries=self.retries,
            ceiling=self.ceiling,
            notes=self.notes,
            watermark=self.watermark,
            threshold=self.threshold,
            ratio=self.ratio,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_cache_entry_proposal(code: str, title: str) -> StrictCacheEntryProposal:
    """Starts a strict cache entry proposal in status idle."""
    return StrictCacheEntryProposal(
        code=code,
        title=title,
        active=False,
        margin=0.0,
        retries=0,
        ceiling=0.0,
        notes="",
        watermark=0,
        threshold=0.0,
        ratio=0.0,
        region="",
        status=StrictCacheEntryProposalStatus.IDLE,
    )


class StrictCacheEntryProposalRule(Protocol):
    """A rule a strict cache entry proposal must pass. Check returns its problems, or none."""

    def check(self, item: StrictCacheEntryProposal) -> list[str]: ...


@dataclass
class StrictCacheEntryProposalMarginRangeRule:
    min: float
    max: float

    def check(self, item: StrictCacheEntryProposal) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCacheEntryProposalCodeLengthRule:
    max_length: int

    def check(self, item: StrictCacheEntryProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCacheEntryProposalActiveGuardRule:
    limit: float

    def check(self, item: StrictCacheEntryProposal) -> list[str]:
        if item.active and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while active"]
        return []


@dataclass
class StrictCacheEntryProposalWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StrictCacheEntryProposal) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCacheEntryProposalValidator:
    """Runs every rule of a strict cache entry proposal."""

    rules: list[StrictCacheEntryProposalRule]

    def validate(self, item: StrictCacheEntryProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictCacheEntryProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCacheEntryProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cache_entry_proposal_validator() -> StrictCacheEntryProposalValidator:
    return StrictCacheEntryProposalValidator(
        rules=[StrictCacheEntryProposalMarginRangeRule(min=9.6, max=4436.2), StrictCacheEntryProposalCodeLengthRule(max_length=1000), StrictCacheEntryProposalActiveGuardRule(limit=1.3), StrictCacheEntryProposalWatermarkRangeRule(min=80, max=255)],
    )


class StrictCacheEntryProposalStore(Protocol):
    """Keeps strict cache entry proposals by code."""

    def find(self, code: str) -> StrictCacheEntryProposal | None: ...

    def save(self, item: StrictCacheEntryProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCacheEntryProposal]: ...


@dataclass
class MemoryStrictCacheEntryProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCacheEntryProposal]
    order: list[str]

    def find(self, code: str) -> StrictCacheEntryProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCacheEntryProposal) -> None:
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

    def list(self) -> list[StrictCacheEntryProposal]:
        out: list[StrictCacheEntryProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cache_entry_proposal_store() -> StrictCacheEntryProposalStore:
    return MemoryStrictCacheEntryProposalStore(items={}, order=[])


@dataclass
class CachedStrictCacheEntryProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCacheEntryProposalStore
    entries: dict[str, StrictCacheEntryProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCacheEntryProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCacheEntryProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCacheEntryProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCacheEntryProposal]:
        return self.inner.list()


def new_cached_strict_cache_entry_proposal_store(
    inner: MemoryStrictCacheEntryProposalStore,
    ttl: int,
    clock: Clock,
) -> StrictCacheEntryProposalStore:
    return CachedStrictCacheEntryProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCacheEntryProposalQuery:
    """Selects strict cache entry proposals. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCacheEntryProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCacheEntryProposal]) -> list[StrictCacheEntryProposal]:
        matched: list[StrictCacheEntryProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cache_entry_proposals(
    store: StrictCacheEntryProposalStore,
    query: StrictCacheEntryProposalQuery,
) -> list[StrictCacheEntryProposal]:
    return query.apply(store.list())


class StrictCacheEntryProposalAdjuster(Protocol):
    """One step of the strict cache entry proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictCacheEntryProposal, value: float) -> float: ...


@dataclass
class MinimumStrictCacheEntryProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictCacheEntryProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictCacheEntryProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictCacheEntryProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictCacheEntryProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictCacheEntryProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictCacheEntryProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictCacheEntryProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionStrictCacheEntryProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: StrictCacheEntryProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictCacheEntryProposalEngine:
    """Runs the strict cache entry proposal steps in order and keeps a trace of each."""

    steps: list[StrictCacheEntryProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictCacheEntryProposal) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictCacheEntryProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_cache_entry_proposal_engine() -> StrictCacheEntryProposalEngine:
    return StrictCacheEntryProposalEngine(
        steps=[MinimumStrictCacheEntryProposalAdjuster(minimum=3.4), PercentStrictCacheEntryProposalAdjuster(percent=18.8), RoundingStrictCacheEntryProposalAdjuster(step=5.0), TieredStrictCacheEntryProposalAdjuster(bounds=[1631.0, 7152.0], rates=[0.89, 1.0]), RegionStrictCacheEntryProposalAdjuster(factors={"north": 0.87})],
        trace=[],
        floor=3.0,
        ceiling=48278.1,
    )


@dataclass
class StrictCacheEntryProposalView:
    """How screens and exports show a strict cache entry proposal."""

    code: str
    title_text: str
    active_text: str
    margin_text: str
    retries: str
    ceiling: str
    notes: str
    watermark: str
    threshold: str
    ratio: str
    region_text: str
    status_label: str


def to_strict_cache_entry_proposal_view(item: StrictCacheEntryProposal) -> StrictCacheEntryProposalView:
    return StrictCacheEntryProposalView(
        code=item.code,
        title_text=truncate(item.title, 64),
        active_text=f"{item.active}",
        margin_text=format(item.margin, ".2f"),
        retries=str(item.retries),
        ceiling=format(item.ceiling, ".2f"),
        notes=item.notes,
        watermark=str(item.watermark),
        threshold=format(item.threshold, ".2f"),
        ratio=format(item.ratio, ".2f"),
        region_text=truncate(item.region, 80),
        status_label=f"{item.status}".upper(),
    )


def to_strict_cache_entry_proposal_views(
    items: list[StrictCacheEntryProposal],
) -> list[StrictCacheEntryProposalView]:
    views: list[StrictCacheEntryProposalView] = []
    for item in items:
        views.append(to_strict_cache_entry_proposal_view(item))
    return views


def sum_strict_cache_entry_proposal_view(view: StrictCacheEntryProposalView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_retries = int(view.retries)
    parsed_ceiling = float(view.ceiling)
    return parsed_margin + float(parsed_retries) + parsed_ceiling


@dataclass
class StrictCacheEntryProposalCoordinator:
    """Moves strict cache entry proposals through their life cycle and keeps a journal of what it did."""

    store: StrictCacheEntryProposalStore
    validator: StrictCacheEntryProposalValidator
    clock: Clock
    journal: list[str]
    engine: StrictCacheEntryProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictCacheEntryProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictCacheEntryProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry proposal {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_strict_cache_entry_proposal_coordinator(
    store: StrictCacheEntryProposalStore,
    clock: Clock,
) -> StrictCacheEntryProposalCoordinator:
    return StrictCacheEntryProposalCoordinator(
        store=store,
        validator=default_strict_cache_entry_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_cache_entry_proposal_engine(),
    )


def strict_cache_entry_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_cache_entry_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_cache_entry_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20342.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20342.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_strict_cache_entry_proposal_code(code: str) -> str:
    """Puts a strict cache entry proposal code in its canonical SCEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCEP-"):
        return clean
    return f"SCEP-{clean.replace(' ', '-')}"
