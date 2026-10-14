"""Dead letter manifests: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterManifestStatus(StrEnum):
    """Where a dead letter manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DeadLetterManifest:
    """One dead letter manifest, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    budget: float
    locale: str
    unit: str
    ends_at: int
    status: DeadLetterManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterManifestStatus) -> bool:
        match self.status:
            case DeadLetterManifestStatus.CREATED:
                match next_:
                    case DeadLetterManifestStatus.PUBLISHED | DeadLetterManifestStatus.RETIRED:
                        return True
                return False
            case DeadLetterManifestStatus.VALIDATED:
                return next_ == DeadLetterManifestStatus.RETIRED
            case DeadLetterManifestStatus.PUBLISHED:
                match next_:
                    case DeadLetterManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(self.budget + float(self.ends_at), 2)

    def copy(self) -> DeadLetterManifest:
        return DeadLetterManifest(
            code=self.code,
            name=self.name,
            currency=self.currency,
            budget=self.budget,
            locale=self.locale,
            unit=self.unit,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_dead_letter_manifest(code: str, name: str) -> DeadLetterManifest:
    """Starts a dead letter manifest in status created."""
    return DeadLetterManifest(
        code=code,
        name=name,
        currency="",
        budget=0.0,
        locale="",
        unit="",
        ends_at=0,
        status=DeadLetterManifestStatus.CREATED,
    )


class DeadLetterManifestRule(Protocol):
    """A rule a dead letter manifest must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterManifest) -> list[str]: ...


@dataclass
class DeadLetterManifestRequiredNameRule:
    message: str

    def check(self, item: DeadLetterManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterManifestEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterManifest) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterManifestCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterManifestValidator:
    """Runs every rule of a dead letter manifest."""

    rules: list[DeadLetterManifestRule]

    def validate(self, item: DeadLetterManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_manifest_validator() -> DeadLetterManifestValidator:
    return DeadLetterManifestValidator(
        rules=[DeadLetterManifestRequiredNameRule(message="dead letter manifest needs a value"), DeadLetterManifestEndsAtRangeRule(min=120, max=86400), DeadLetterManifestCodeLengthRule(max_length=16)],
    )


class DeadLetterManifestStore(Protocol):
    """Keeps dead letter manifests by code."""

    def find(self, code: str) -> DeadLetterManifest | None: ...

    def save(self, item: DeadLetterManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterManifest]: ...


@dataclass
class MemoryDeadLetterManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterManifest]
    order: list[str]

    def find(self, code: str) -> DeadLetterManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterManifest) -> None:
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

    def list(self) -> list[DeadLetterManifest]:
        out: list[DeadLetterManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_manifest_store() -> DeadLetterManifestStore:
    return MemoryDeadLetterManifestStore(items={}, order=[])


@dataclass
class CachedDeadLetterManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterManifestStore
    entries: dict[str, DeadLetterManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterManifest]:
        return self.inner.list()


def new_cached_dead_letter_manifest_store(
    inner: MemoryDeadLetterManifestStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterManifestStore:
    return CachedDeadLetterManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterManifestQuery:
    """Selects dead letter manifests. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterManifest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterManifest]) -> list[DeadLetterManifest]:
        matched: list[DeadLetterManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_manifests(
    store: DeadLetterManifestStore,
    query: DeadLetterManifestQuery,
) -> list[DeadLetterManifest]:
    return query.apply(store.list())


class DeadLetterManifestStep(Protocol):
    """One step of the dead letter manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterManifest, value: float) -> float: ...


@dataclass
class LocaleDeadLetterManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DeadLetterManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDeadLetterManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDeadLetterManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeadLetterManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDeadLetterManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterManifestEngine:
    """Runs the dead letter manifest steps in order and keeps a trace of each."""

    steps: list[DeadLetterManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeadLetterManifest) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dead_letter_manifest_engine(flags: Registry) -> DeadLetterManifestEngine:
    return DeadLetterManifestEngine(
        steps=[LocaleDeadLetterManifestAdjuster(factors={"retail": 0.86, "north": 1.03}), CapDeadLetterManifestAdjuster(cap=33012.0), PercentDeadLetterManifestAdjuster(percent=5.1), TieredDeadLetterManifestAdjuster(bounds=[3686.0, 8225.0], rates=[1.17, 0.94]), FlaggedDeadLetterManifestAdjuster(flags=flags, flag="dead-letter-manifest-global", percent=1.4)],
        trace=[],
        floor=3.3,
        ceiling=31349.5,
    )


@dataclass
class DeadLetterManifestReport:
    """Totals of dead letter manifests by locale."""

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


def build_dead_letter_manifest_report(
    title: str,
    items: list[DeadLetterManifest],
    clock: Clock,
) -> DeadLetterManifestReport:
    groups: dict[str, list[DeadLetterManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return DeadLetterManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_dead_letter_manifest(score: float) -> str:
    """Names the band a dead letter manifest score falls in."""
    if score < 41.2:
        return "high"
    if score < 98.9:
        return "low"
    return "ok"


def normalize_dead_letter_manifest_code(code: str) -> str:
    """Puts a dead letter manifest code in its canonical DLM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLM-"):
        return clean
    return f"DLM-{clean.replace(' ', '-')}"


def dead_letter_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def dead_letter_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97446.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97446.0:
            break
        spent += amount
        accepted += 1
    return accepted
