"""Consent scores: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentScoreStatus(StrEnum):
    """Where a consent score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsentScore:
    """A consent score as the consent team keeps it."""

    code: str
    label: str
    drift: float
    owner_id: str
    owner_team: str
    unit: str
    starts_at: int
    row_count: int
    duration_minutes: int
    grace_days: int
    bytes_scanned: int
    status: ConsentScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsentScoreStatus) -> bool:
        match self.status:
            case ConsentScoreStatus.PROPOSED:
                match next_:
                    case ConsentScoreStatus.APPROVED | ConsentScoreStatus.WITHDRAWN:
                        return True
                return False
            case ConsentScoreStatus.APPROVED:
                return next_ == ConsentScoreStatus.WITHDRAWN
            case ConsentScoreStatus.REJECTED:
                match next_:
                    case ConsentScoreStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(self.drift * float(self.starts_at), 2)

    def copy(self) -> ConsentScore:
        return ConsentScore(
            code=self.code,
            label=self.label,
            drift=self.drift,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            unit=self.unit,
            starts_at=self.starts_at,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_consent_score(code: str, label: str) -> ConsentScore:
    """Starts a consent score in status proposed."""
    return ConsentScore(
        code=code,
        label=label,
        drift=0.0,
        owner_id="",
        owner_team="",
        unit="",
        starts_at=0,
        row_count=0,
        duration_minutes=0,
        grace_days=0,
        bytes_scanned=0,
        status=ConsentScoreStatus.PROPOSED,
    )


class ConsentScoreStore(Protocol):
    """Keeps consent scores by code."""

    def find(self, code: str) -> ConsentScore | None: ...

    def save(self, item: ConsentScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentScore]: ...


@dataclass
class MemoryConsentScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentScore]
    order: list[str]

    def find(self, code: str) -> ConsentScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentScore) -> None:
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

    def list(self) -> list[ConsentScore]:
        out: list[ConsentScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_score_store() -> ConsentScoreStore:
    return MemoryConsentScoreStore(items={}, order=[])


@dataclass
class CachedConsentScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentScoreStore
    entries: dict[str, ConsentScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentScore]:
        return self.inner.list()


def new_cached_consent_score_store(inner: MemoryConsentScoreStore, ttl: int, clock: Clock) -> ConsentScoreStore:
    return CachedConsentScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentScoreQuery:
    """Selects consent scores. Empty fields match all."""

    owner_team: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentScore]) -> list[ConsentScore]:
        matched: list[ConsentScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_scores(store: ConsentScoreStore, query: ConsentScoreQuery) -> list[ConsentScore]:
    return query.apply(store.list())


class ConsentScoreFactor(Protocol):
    """One step of the consent score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentScore, value: float) -> float: ...


@dataclass
class CapConsentScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsentScoreRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: ConsentScore, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TieredConsentScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingConsentScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamConsentScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ConsentScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedConsentScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentScoreEngine:
    """Runs the consent score steps in order and keeps a trace of each."""

    steps: list[ConsentScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsentScore) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consent_score_engine(flags: Registry) -> ConsentScoreEngine:
    return ConsentScoreEngine(
        steps=[CapConsentScoreAdjuster(cap=36903.0), ConsentScoreRowCountOffsetAdjuster(weight=1.41), TieredConsentScoreAdjuster(bounds=[1533.0, 5636.0, 8671.0], rates=[0.8, 1.17, 1.02]), RoundingConsentScoreAdjuster(step=0.25), OwnerTeamConsentScoreAdjuster(factors={"central": 1.38}), FlaggedConsentScoreAdjuster(flags=flags, flag="consent-score-lenient", percent=-6.5)],
        trace=[],
        floor=1.5,
        ceiling=13414.3,
    )


@dataclass
class ConsentScoreReport:
    """Totals of consent scores by owner team."""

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


def build_consent_score_report(title: str, items: list[ConsentScore], clock: Clock) -> ConsentScoreReport:
    groups: dict[str, list[ConsentScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return ConsentScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_consent_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_consent_score_code(code: str) -> str:
    """Puts a consent score code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def classify_consent_score(score: float) -> str:
    """Names the band a consent score score falls in."""
    if score < 15.5:
        return "low"
    if score < 20.7:
        return "elevated"
    if score < 79.7:
        return "ok"
    if score < 87.2:
        return "medium"
    return "high"
