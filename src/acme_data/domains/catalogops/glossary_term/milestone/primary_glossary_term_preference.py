"""Primary glossary term preferences: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryGlossaryTermPreferenceStatus(StrEnum):
    """Where a primary glossary term preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryGlossaryTermPreference:
    """A primary glossary term preference. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    owner_team: str
    window_days: int
    retries: int
    channel: str
    bytes_scanned: int
    margin: float
    active: bool
    title: str
    status: PrimaryGlossaryTermPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryGlossaryTermPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryGlossaryTermPreferenceStatus) -> bool:
        match self.status:
            case PrimaryGlossaryTermPreferenceStatus.PLANNED:
                match next_:
                    case PrimaryGlossaryTermPreferenceStatus.CANCELLED:
                        return True
                return False
            case PrimaryGlossaryTermPreferenceStatus.SCHEDULED:
                return next_ == PrimaryGlossaryTermPreferenceStatus.IN_PROGRESS or next_ == PrimaryGlossaryTermPreferenceStatus.COMPLETED
            case PrimaryGlossaryTermPreferenceStatus.IN_PROGRESS:
                return next_ == PrimaryGlossaryTermPreferenceStatus.COMPLETED or next_ == PrimaryGlossaryTermPreferenceStatus.CANCELLED
            case PrimaryGlossaryTermPreferenceStatus.COMPLETED:
                return next_ == PrimaryGlossaryTermPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryGlossaryTermPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary glossary term preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary glossary term preference'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.retries) - float(self.bytes_scanned), 2)

    def copy(self) -> PrimaryGlossaryTermPreference:
        return PrimaryGlossaryTermPreference(
            code=self.code,
            label=self.label,
            column=self.column,
            owner_team=self.owner_team,
            window_days=self.window_days,
            retries=self.retries,
            channel=self.channel,
            bytes_scanned=self.bytes_scanned,
            margin=self.margin,
            active=self.active,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_glossary_term_preference(code: str, label: str) -> PrimaryGlossaryTermPreference:
    """Starts a primary glossary term preference in status planned."""
    return PrimaryGlossaryTermPreference(
        code=code,
        label=label,
        column="",
        owner_team="",
        window_days=0,
        retries=0,
        channel="",
        bytes_scanned=0,
        margin=0.0,
        active=False,
        title="",
        status=PrimaryGlossaryTermPreferenceStatus.PLANNED,
    )


class PrimaryGlossaryTermPreferenceRule(Protocol):
    """A rule a primary glossary term preference must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryGlossaryTermPreference) -> list[str]: ...


@dataclass
class PrimaryGlossaryTermPreferenceRequiredLabelRule:
    message: str

    def check(self, item: PrimaryGlossaryTermPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGlossaryTermPreferenceRequiredOwnerTeamRule:
    message: str

    def check(self, item: PrimaryGlossaryTermPreference) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGlossaryTermPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryGlossaryTermPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryGlossaryTermPreferenceValidator:
    """Runs every rule of a primary glossary term preference."""

    rules: list[PrimaryGlossaryTermPreferenceRule]

    def validate(self, item: PrimaryGlossaryTermPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryGlossaryTermPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryGlossaryTermPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_glossary_term_preference_validator() -> PrimaryGlossaryTermPreferenceValidator:
    return PrimaryGlossaryTermPreferenceValidator(
        rules=[PrimaryGlossaryTermPreferenceRequiredLabelRule(message="primary glossary term preference needs this field"), PrimaryGlossaryTermPreferenceRequiredOwnerTeamRule(message="primary glossary term preference needs an entry"), PrimaryGlossaryTermPreferenceCodePrefixRule(prefix="ACM")],
    )


class PrimaryGlossaryTermPreferenceStore(Protocol):
    """Keeps primary glossary term preferences by code."""

    def find(self, code: str) -> PrimaryGlossaryTermPreference | None: ...

    def save(self, item: PrimaryGlossaryTermPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryGlossaryTermPreference]: ...


@dataclass
class MemoryPrimaryGlossaryTermPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryGlossaryTermPreference]
    order: list[str]

    def find(self, code: str) -> PrimaryGlossaryTermPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryGlossaryTermPreference) -> None:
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

    def list(self) -> list[PrimaryGlossaryTermPreference]:
        out: list[PrimaryGlossaryTermPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_glossary_term_preference_store() -> PrimaryGlossaryTermPreferenceStore:
    return MemoryPrimaryGlossaryTermPreferenceStore(items={}, order=[])


@dataclass
class CachedPrimaryGlossaryTermPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryGlossaryTermPreferenceStore
    entries: dict[str, PrimaryGlossaryTermPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryGlossaryTermPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryGlossaryTermPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryGlossaryTermPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryGlossaryTermPreference]:
        return self.inner.list()


def new_cached_primary_glossary_term_preference_store(
    inner: MemoryPrimaryGlossaryTermPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryGlossaryTermPreferenceStore:
    return CachedPrimaryGlossaryTermPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryGlossaryTermPreferenceQuery:
    """Selects primary glossary term preferences. Empty fields match all."""

    owner_team: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryGlossaryTermPreference) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryGlossaryTermPreference]) -> list[PrimaryGlossaryTermPreference]:
        matched: list[PrimaryGlossaryTermPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_glossary_term_preferences(
    store: PrimaryGlossaryTermPreferenceStore,
    query: PrimaryGlossaryTermPreferenceQuery,
) -> list[PrimaryGlossaryTermPreference]:
    return query.apply(store.list())


class PrimaryGlossaryTermPreferenceModifier(Protocol):
    """One step of the primary glossary term preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryGlossaryTermPreference, value: float) -> float: ...


@dataclass
class PercentPrimaryGlossaryTermPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryGlossaryTermPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryGlossaryTermPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryGlossaryTermPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryGlossaryTermPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryGlossaryTermPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryGlossaryTermPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryGlossaryTermPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryGlossaryTermPreferenceEngine:
    """Runs the primary glossary term preference steps in order and keeps a trace of each."""

    steps: list[PrimaryGlossaryTermPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryGlossaryTermPreference) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryGlossaryTermPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_glossary_term_preference_engine() -> PrimaryGlossaryTermPreferenceEngine:
    return PrimaryGlossaryTermPreferenceEngine(
        steps=[PercentPrimaryGlossaryTermPreferenceAdjuster(percent=-6.0), MinimumPrimaryGlossaryTermPreferenceAdjuster(minimum=47.3), TieredPrimaryGlossaryTermPreferenceAdjuster(bounds=[8613.0, 8695.0], rates=[0.97, 1.07]), RoundingPrimaryGlossaryTermPreferenceAdjuster(step=5.0)],
        trace=[],
        floor=3.4,
        ceiling=53513.3,
    )


@dataclass
class PrimaryGlossaryTermPreferenceView:
    """How screens and exports show a primary glossary term preference."""

    code: str
    label: str
    column_text: str
    owner_team: str
    window_days_text: str
    retries_text: str
    channel: str
    bytes_scanned_text: str
    margin: str
    active: str
    title: str
    status_label: str


def to_primary_glossary_term_preference_view(
    item: PrimaryGlossaryTermPreference,
) -> PrimaryGlossaryTermPreferenceView:
    return PrimaryGlossaryTermPreferenceView(
        code=item.code,
        label=item.label,
        column_text=item.column,
        owner_team=item.owner_team,
        window_days_text=str(item.window_days),
        retries_text=str(item.retries),
        channel=item.channel,
        bytes_scanned_text=str(item.bytes_scanned),
        margin=format(item.margin, ".2f"),
        active=f"{item.active}",
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_primary_glossary_term_preference_views(
    items: list[PrimaryGlossaryTermPreference],
) -> list[PrimaryGlossaryTermPreferenceView]:
    views: list[PrimaryGlossaryTermPreferenceView] = []
    for item in items:
        views.append(to_primary_glossary_term_preference_view(item))
    return views


def sum_primary_glossary_term_preference_view(view: PrimaryGlossaryTermPreferenceView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_retries = int(view.retries_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_window_days) + float(parsed_retries) + float(parsed_bytes_scanned)


@dataclass
class PrimaryGlossaryTermPreferenceDesk:
    """Moves primary glossary term preferences through their life cycle and keeps a journal of what it did."""

    store: PrimaryGlossaryTermPreferenceStore
    validator: PrimaryGlossaryTermPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryGlossaryTermPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary glossary term preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryGlossaryTermPreferenceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary glossary term preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryGlossaryTermPreferenceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary glossary term preference {code} not found")
        result = self.engine.price(item)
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


def new_primary_glossary_term_preference_desk(
    store: PrimaryGlossaryTermPreferenceStore,
    clock: Clock,
) -> PrimaryGlossaryTermPreferenceDesk:
    return PrimaryGlossaryTermPreferenceDesk(
        store=store,
        validator=default_primary_glossary_term_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_glossary_term_preference_engine(),
    )


def merge_primary_glossary_term_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_glossary_term_preference(score: float) -> str:
    """Names the band a primary glossary term preference score falls in."""
    if score < 9.3:
        return "medium"
    if score < 48.4:
        return "watch"
    if score < 49.8:
        return "elevated"
    if score < 95.7:
        return "high"
    return "low"


def probe_primary_glossary_term_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-glossary-term-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
