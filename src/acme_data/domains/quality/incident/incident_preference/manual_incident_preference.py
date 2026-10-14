"""Manual incident preferences: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualIncidentPreferenceStatus(StrEnum):
    """Where a manual incident preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualIncidentPreference:
    """The record of a manual incident preference and its current status."""

    code: str
    label: str
    floor_value: float
    capacity: int
    window_days: int
    revision: int
    tags: list[str]
    status: ManualIncidentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIncidentPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualIncidentPreferenceStatus) -> bool:
        match self.status:
            case ManualIncidentPreferenceStatus.IDLE:
                return next_ == ManualIncidentPreferenceStatus.READY or next_ == ManualIncidentPreferenceStatus.STOPPED
            case ManualIncidentPreferenceStatus.WARMING:
                match next_:
                    case ManualIncidentPreferenceStatus.READY | ManualIncidentPreferenceStatus.STOPPED:
                        return True
                return False
            case ManualIncidentPreferenceStatus.READY:
                return next_ == ManualIncidentPreferenceStatus.DRAINING
            case ManualIncidentPreferenceStatus.DRAINING:
                return next_ == ManualIncidentPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: ManualIncidentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual incident preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.capacity) - self.floor_value, 2)

    def copy(self) -> ManualIncidentPreference:
        return ManualIncidentPreference(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            capacity=self.capacity,
            window_days=self.window_days,
            revision=self.revision,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_incident_preference(code: str, label: str) -> ManualIncidentPreference:
    """Starts a manual incident preference in status idle."""
    return ManualIncidentPreference(
        code=code,
        label=label,
        floor_value=0.0,
        capacity=0,
        window_days=0,
        revision=0,
        tags=[],
        status=ManualIncidentPreferenceStatus.IDLE,
    )


class ManualIncidentPreferenceRule(Protocol):
    """A rule a manual incident preference must pass. Check returns its problems, or none."""

    def check(self, item: ManualIncidentPreference) -> list[str]: ...


@dataclass
class ManualIncidentPreferenceRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualIncidentPreference) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ManualIncidentPreferenceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualIncidentPreference) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualIncidentPreferenceRequiredLabelRule:
    message: str

    def check(self, item: ManualIncidentPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIncidentPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualIncidentPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class ManualIncidentPreferenceRequiredCodeRule:
    message: str

    def check(self, item: ManualIncidentPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIncidentPreferenceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ManualIncidentPreference) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ManualIncidentPreferenceValidator:
    """Runs every rule of a manual incident preference."""

    rules: list[ManualIncidentPreferenceRule]

    def validate(self, item: ManualIncidentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualIncidentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIncidentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_incident_preference_validator() -> ManualIncidentPreferenceValidator:
    return ManualIncidentPreferenceValidator(
        rules=[ManualIncidentPreferenceRevisionRangeRule(min=64, max=1000), ManualIncidentPreferenceTagsLimitRule(max_count=80, banned=[]), ManualIncidentPreferenceRequiredLabelRule(message="manual incident preference needs a value"), ManualIncidentPreferenceAllowedCodeRule(allowed=["tiered"]), ManualIncidentPreferenceRequiredCodeRule(message="manual incident preference needs this field"), ManualIncidentPreferenceCapacityRangeRule(min=80, max=1000)],
    )


class ManualIncidentPreferenceStore(Protocol):
    """Keeps manual incident preferences by code."""

    def find(self, code: str) -> ManualIncidentPreference | None: ...

    def save(self, item: ManualIncidentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualIncidentPreference]: ...


@dataclass
class MemoryManualIncidentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualIncidentPreference]
    order: list[str]

    def find(self, code: str) -> ManualIncidentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualIncidentPreference) -> None:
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

    def list(self) -> list[ManualIncidentPreference]:
        out: list[ManualIncidentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_incident_preference_store() -> ManualIncidentPreferenceStore:
    return MemoryManualIncidentPreferenceStore(items={}, order=[])


@dataclass
class CachedManualIncidentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualIncidentPreferenceStore
    entries: dict[str, ManualIncidentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualIncidentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualIncidentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualIncidentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualIncidentPreference]:
        return self.inner.list()


def new_cached_manual_incident_preference_store(
    inner: MemoryManualIncidentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ManualIncidentPreferenceStore:
    return CachedManualIncidentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualIncidentPreferenceQuery:
    """Selects manual incident preferences. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualIncidentPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualIncidentPreference]) -> list[ManualIncidentPreference]:
        matched: list[ManualIncidentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_incident_preferences(
    store: ManualIncidentPreferenceStore,
    query: ManualIncidentPreferenceQuery,
) -> list[ManualIncidentPreference]:
    return query.apply(store.list())


class ManualIncidentPreferenceStep(Protocol):
    """One step of the manual incident preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualIncidentPreference, value: float) -> float: ...


@dataclass
class TieredManualIncidentPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualIncidentPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualIncidentPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualIncidentPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelManualIncidentPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualIncidentPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualIncidentPreferenceEngine:
    """Runs the manual incident preference steps in order and keeps a trace of each."""

    steps: list[ManualIncidentPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualIncidentPreference) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ManualIncidentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_incident_preference_engine() -> ManualIncidentPreferenceEngine:
    return ManualIncidentPreferenceEngine(
        steps=[TieredManualIncidentPreferenceAdjuster(bounds=[3914.0, 6997.0], rates=[0.86, 0.86]), RoundingManualIncidentPreferenceAdjuster(step=0.1), LabelManualIncidentPreferenceAdjuster(factors={"west": 0.94, "central": 0.94, "south": 0.78})],
        trace=[],
        floor=4.6,
        ceiling=40294.1,
    )


@dataclass
class ManualIncidentPreferenceView:
    """How screens and exports show a manual incident preference."""

    code: str
    label_text: str
    floor_value_text: str
    capacity_text: str
    window_days_text: str
    revision: str
    status_label: str


def to_manual_incident_preference_view(item: ManualIncidentPreference) -> ManualIncidentPreferenceView:
    return ManualIncidentPreferenceView(
        code=truncate(item.code, 40),
        label_text=truncate(item.label, 40),
        floor_value_text=format(item.floor_value, ".2f"),
        capacity_text=str(item.capacity),
        window_days_text=str(item.window_days),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_manual_incident_preference_views(
    items: list[ManualIncidentPreference],
) -> list[ManualIncidentPreferenceView]:
    views: list[ManualIncidentPreferenceView] = []
    for item in items:
        views.append(to_manual_incident_preference_view(item))
    return views


def sum_manual_incident_preference_view(view: ManualIncidentPreferenceView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_capacity = int(view.capacity_text)
    parsed_window_days = int(view.window_days_text)
    return parsed_floor_value + float(parsed_capacity) + float(parsed_window_days)


@dataclass
class ManualIncidentPreferenceReport:
    """Totals of manual incident preferences by label."""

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


def build_manual_incident_preference_report(
    title: str,
    items: list[ManualIncidentPreference],
    clock: Clock,
) -> ManualIncidentPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualIncidentPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualIncidentPreferenceService:
    """Moves manual incident preferences through their life cycle and keeps a journal of what it did."""

    store: ManualIncidentPreferenceStore
    validator: ManualIncidentPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: ManualIncidentPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual incident preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualIncidentPreferenceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual incident preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualIncidentPreferenceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual incident preference {code} not found")
        result = self.engine.price(item)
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


def new_manual_incident_preference_service(
    store: ManualIncidentPreferenceStore,
    clock: Clock,
) -> ManualIncidentPreferenceService:
    return ManualIncidentPreferenceService(
        store=store,
        validator=default_manual_incident_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_incident_preference_engine(),
    )


def probe_manual_incident_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-incident-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_manual_incident_preference(score: float) -> str:
    """Names the band a manual incident preference score falls in."""
    if score < 2.2:
        return "low"
    if score < 27.7:
        return "critical"
    if score < 67.5:
        return "minimal"
    if score < 81.7:
        return "elevated"
    return "medium"
