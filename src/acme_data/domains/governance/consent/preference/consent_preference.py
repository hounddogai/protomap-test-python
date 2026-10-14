"""Consent preferences: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentPreferenceStatus(StrEnum):
    """Where a consent preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsentPreference:
    """The record of a consent preference and its current status."""

    code: str
    title: str
    limit: int
    maximum: float
    name: str
    bytes_scanned: int
    sample_rate: float
    amount: float
    status: ConsentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsentPreferenceStatus) -> bool:
        match self.status:
            case ConsentPreferenceStatus.CREATED:
                match next_:
                    case ConsentPreferenceStatus.VALIDATED | ConsentPreferenceStatus.PUBLISHED:
                        return True
                return False
            case ConsentPreferenceStatus.VALIDATED:
                match next_:
                    case ConsentPreferenceStatus.PUBLISHED:
                        return True
                return False
            case ConsentPreferenceStatus.PUBLISHED:
                return next_ == ConsentPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: ConsentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(self.maximum + float(self.limit), 2)

    def copy(self) -> ConsentPreference:
        return ConsentPreference(
            code=self.code,
            title=self.title,
            limit=self.limit,
            maximum=self.maximum,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            sample_rate=self.sample_rate,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consent_preference(code: str, title: str) -> ConsentPreference:
    """Starts a consent preference in status created."""
    return ConsentPreference(
        code=code,
        title=title,
        limit=0,
        maximum=0.0,
        name="",
        bytes_scanned=0,
        sample_rate=0.0,
        amount=0.0,
        status=ConsentPreferenceStatus.CREATED,
    )


class ConsentPreferenceRule(Protocol):
    """A rule a consent preference must pass. Check returns its problems, or none."""

    def check(self, item: ConsentPreference) -> list[str]: ...


@dataclass
class ConsentPreferenceSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ConsentPreference) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ConsentPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: ConsentPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentPreferenceLimitRangeRule:
    min: int
    max: int

    def check(self, item: ConsentPreference) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentPreferenceValidator:
    """Runs every rule of a consent preference."""

    rules: list[ConsentPreferenceRule]

    def validate(self, item: ConsentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_preference_validator() -> ConsentPreferenceValidator:
    return ConsentPreferenceValidator(
        rules=[ConsentPreferenceSampleRateRangeRule(min=5.2, max=1737.3), ConsentPreferenceTitleLengthRule(max_length=3600), ConsentPreferenceLimitRangeRule(min=32, max=1000)],
    )


class ConsentPreferenceStore(Protocol):
    """Keeps consent preferences by code."""

    def find(self, code: str) -> ConsentPreference | None: ...

    def save(self, item: ConsentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentPreference]: ...


@dataclass
class MemoryConsentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentPreference]
    order: list[str]

    def find(self, code: str) -> ConsentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentPreference) -> None:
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

    def list(self) -> list[ConsentPreference]:
        out: list[ConsentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_preference_store() -> ConsentPreferenceStore:
    return MemoryConsentPreferenceStore(items={}, order=[])


@dataclass
class CachedConsentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentPreferenceStore
    entries: dict[str, ConsentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentPreference]:
        return self.inner.list()


def new_cached_consent_preference_store(
    inner: MemoryConsentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ConsentPreferenceStore:
    return CachedConsentPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentPreferenceQuery:
    """Selects consent preferences. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentPreference]) -> list[ConsentPreference]:
        matched: list[ConsentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_preferences(
    store: ConsentPreferenceStore,
    query: ConsentPreferenceQuery,
) -> list[ConsentPreference]:
    return query.apply(store.list())


class ConsentPreferenceAdjuster(Protocol):
    """One step of the consent preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentPreference, value: float) -> float: ...


@dataclass
class PercentConsentPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsentPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedConsentPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsentPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsentPreferenceEngine:
    """Runs the consent preference steps in order and keeps a trace of each."""

    steps: list[ConsentPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentPreference) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_preference_engine(flags: Registry) -> ConsentPreferenceEngine:
    return ConsentPreferenceEngine(
        steps=[PercentConsentPreferenceAdjuster(percent=3.9), RoundingConsentPreferenceAdjuster(step=1.0), FlaggedConsentPreferenceAdjuster(flags=flags, flag="consent-preference-fallback", percent=-1.8), TieredConsentPreferenceAdjuster(bounds=[1829.0, 7000.0, 9794.0, 9839.0], rates=[1.16, 0.9, 1.17, 1.2])],
        trace=[],
        floor=1.8,
        ceiling=99701.9,
    )


@dataclass
class ConsentPreferenceView:
    """How screens and exports show a consent preference."""

    code: str
    title_text: str
    limit: str
    maximum: str
    name: str
    bytes_scanned: str
    sample_rate: str
    amount: str
    status_label: str


def to_consent_preference_view(item: ConsentPreference) -> ConsentPreferenceView:
    return ConsentPreferenceView(
        code=item.code,
        title_text=truncate(item.title, 40),
        limit=str(item.limit),
        maximum=format(item.maximum, ".2f"),
        name=item.name,
        bytes_scanned=str(item.bytes_scanned),
        sample_rate=format(item.sample_rate, ".2f"),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consent_preference_views(items: list[ConsentPreference]) -> list[ConsentPreferenceView]:
    views: list[ConsentPreferenceView] = []
    for item in items:
        views.append(to_consent_preference_view(item))
    return views


def sum_consent_preference_view(view: ConsentPreferenceView) -> float:
    parsed_limit = int(view.limit)
    parsed_maximum = float(view.maximum)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_limit) + parsed_maximum + float(parsed_bytes_scanned)


@dataclass
class ConsentPreferenceReport:
    """Totals of consent preferences by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_consent_preference_report(
    title: str,
    items: list[ConsentPreference],
    clock: Clock,
) -> ConsentPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ConsentPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentPreferenceDesk:
    """Moves consent preferences through their life cycle and keeps a journal of what it did."""

    store: ConsentPreferenceStore
    validator: ConsentPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: ConsentPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent preference {code} not found")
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


def new_consent_preference_desk(
    store: ConsentPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> ConsentPreferenceDesk:
    return ConsentPreferenceDesk(
        store=store,
        validator=default_consent_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_preference_engine(flags),
    )


def consent_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consent_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
