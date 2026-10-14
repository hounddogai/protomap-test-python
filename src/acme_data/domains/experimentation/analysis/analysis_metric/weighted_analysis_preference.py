"""Weighted analysis preferences: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedAnalysisPreferenceStatus(StrEnum):
    """Where a weighted analysis preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedAnalysisPreference:
    """A weighted analysis preference. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    row_count: int
    weight: float
    external_ref: str
    category: str
    channel: str
    window_days: int
    expires_at: int
    ratio: float
    status: WeightedAnalysisPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAnalysisPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedAnalysisPreferenceStatus) -> bool:
        match self.status:
            case WeightedAnalysisPreferenceStatus.CREATED:
                return next_ == WeightedAnalysisPreferenceStatus.RETIRED
            case WeightedAnalysisPreferenceStatus.VALIDATED:
                return next_ == WeightedAnalysisPreferenceStatus.PUBLISHED or next_ == WeightedAnalysisPreferenceStatus.RETIRED
            case WeightedAnalysisPreferenceStatus.PUBLISHED:
                match next_:
                    case WeightedAnalysisPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedAnalysisPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted analysis preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.ratio + float(self.window_days), 2)

    def copy(self) -> WeightedAnalysisPreference:
        return WeightedAnalysisPreference(
            code=self.code,
            label=self.label,
            name=self.name,
            row_count=self.row_count,
            weight=self.weight,
            external_ref=self.external_ref,
            category=self.category,
            channel=self.channel,
            window_days=self.window_days,
            expires_at=self.expires_at,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_analysis_preference(code: str, label: str) -> WeightedAnalysisPreference:
    """Starts a weighted analysis preference in status created."""
    return WeightedAnalysisPreference(
        code=code,
        label=label,
        name="",
        row_count=0,
        weight=0.0,
        external_ref="",
        category="",
        channel="",
        window_days=0,
        expires_at=0,
        ratio=0.0,
        status=WeightedAnalysisPreferenceStatus.CREATED,
    )


class WeightedAnalysisPreferenceRule(Protocol):
    """A rule a weighted analysis preference must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAnalysisPreference) -> list[str]: ...


@dataclass
class WeightedAnalysisPreferenceRequiredNameRule:
    message: str

    def check(self, item: WeightedAnalysisPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAnalysisPreferenceExternalRefLengthRule:
    max_length: int

    def check(self, item: WeightedAnalysisPreference) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAnalysisPreferenceRequiredLabelRule:
    message: str

    def check(self, item: WeightedAnalysisPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAnalysisPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: WeightedAnalysisPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedAnalysisPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: WeightedAnalysisPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAnalysisPreferenceAllowedChannelRule:
    allowed: list[str]

    def check(self, item: WeightedAnalysisPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is stale"]
        return []


@dataclass
class WeightedAnalysisPreferenceValidator:
    """Runs every rule of a weighted analysis preference."""

    rules: list[WeightedAnalysisPreferenceRule]

    def validate(self, item: WeightedAnalysisPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedAnalysisPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAnalysisPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_analysis_preference_validator() -> WeightedAnalysisPreferenceValidator:
    return WeightedAnalysisPreferenceValidator(
        rules=[WeightedAnalysisPreferenceRequiredNameRule(message="weighted analysis preference needs this field"), WeightedAnalysisPreferenceExternalRefLengthRule(max_length=1000), WeightedAnalysisPreferenceRequiredLabelRule(message="weighted analysis preference needs an entry"), WeightedAnalysisPreferenceCodePrefixRule(prefix="OPS"), WeightedAnalysisPreferenceCodeLengthRule(max_length=86400), WeightedAnalysisPreferenceAllowedChannelRule(allowed=[])],
    )


class WeightedAnalysisPreferenceStore(Protocol):
    """Keeps weighted analysis preferences by code."""

    def find(self, code: str) -> WeightedAnalysisPreference | None: ...

    def save(self, item: WeightedAnalysisPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAnalysisPreference]: ...


@dataclass
class MemoryWeightedAnalysisPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAnalysisPreference]
    order: list[str]

    def find(self, code: str) -> WeightedAnalysisPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAnalysisPreference) -> None:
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

    def list(self) -> list[WeightedAnalysisPreference]:
        out: list[WeightedAnalysisPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_analysis_preference_store() -> WeightedAnalysisPreferenceStore:
    return MemoryWeightedAnalysisPreferenceStore(items={}, order=[])


@dataclass
class CachedWeightedAnalysisPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAnalysisPreferenceStore
    entries: dict[str, WeightedAnalysisPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAnalysisPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAnalysisPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAnalysisPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAnalysisPreference]:
        return self.inner.list()


def new_cached_weighted_analysis_preference_store(
    inner: MemoryWeightedAnalysisPreferenceStore,
    ttl: int,
    clock: Clock,
) -> WeightedAnalysisPreferenceStore:
    return CachedWeightedAnalysisPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAnalysisPreferenceQuery:
    """Selects weighted analysis preferences. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAnalysisPreference) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAnalysisPreference]) -> list[WeightedAnalysisPreference]:
        matched: list[WeightedAnalysisPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_analysis_preferences(
    store: WeightedAnalysisPreferenceStore,
    query: WeightedAnalysisPreferenceQuery,
) -> list[WeightedAnalysisPreference]:
    return query.apply(store.list())


class WeightedAnalysisPreferenceStep(Protocol):
    """One step of the weighted analysis preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAnalysisPreference, value: float) -> float: ...


@dataclass
class CategoryWeightedAnalysisPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: WeightedAnalysisPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedAnalysisPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedAnalysisPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedAnalysisPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedAnalysisPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedAnalysisPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedAnalysisPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedAnalysisPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedAnalysisPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedAnalysisPreferenceExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: WeightedAnalysisPreference, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class WeightedAnalysisPreferenceEngine:
    """Runs the weighted analysis preference steps in order and keeps a trace of each."""

    steps: list[WeightedAnalysisPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedAnalysisPreference) -> float:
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

    def evaluate_all(self, items: list[WeightedAnalysisPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_analysis_preference_engine() -> WeightedAnalysisPreferenceEngine:
    return WeightedAnalysisPreferenceEngine(
        steps=[CategoryWeightedAnalysisPreferenceAdjuster(factors={"west": 1.22, "east": 0.79, "north": 1.04}), MinimumWeightedAnalysisPreferenceAdjuster(minimum=3.2), RoundingWeightedAnalysisPreferenceAdjuster(step=0.5), PercentWeightedAnalysisPreferenceAdjuster(percent=2.5), TieredWeightedAnalysisPreferenceAdjuster(bounds=[4546.0, 5600.0, 6356.0, 8355.0], rates=[1.18, 1.08, 1.1, 1.0]), WeightedAnalysisPreferenceExpiresAtOffsetAdjuster(weight=0.82)],
        trace=[],
        floor=0.7,
        ceiling=23718.8,
    )


@dataclass
class WeightedAnalysisPreferenceView:
    """How screens and exports show a weighted analysis preference."""

    code_text: str
    label: str
    name_text: str
    row_count: str
    weight_text: str
    external_ref_text: str
    category_text: str
    channel: str
    window_days: str
    expires_at: str
    ratio: str
    status_label: str


def to_weighted_analysis_preference_view(item: WeightedAnalysisPreference) -> WeightedAnalysisPreferenceView:
    return WeightedAnalysisPreferenceView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 120),
        name_text=truncate(item.name, 64),
        row_count=str(item.row_count),
        weight_text=format(item.weight, ".2f"),
        external_ref_text=item.external_ref,
        category_text=item.category,
        channel=item.channel,
        window_days=str(item.window_days),
        expires_at=str(item.expires_at),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_analysis_preference_views(
    items: list[WeightedAnalysisPreference],
) -> list[WeightedAnalysisPreferenceView]:
    views: list[WeightedAnalysisPreferenceView] = []
    for item in items:
        views.append(to_weighted_analysis_preference_view(item))
    return views


def sum_weighted_analysis_preference_view(view: WeightedAnalysisPreferenceView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_weight = float(view.weight_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_row_count) + parsed_weight + float(parsed_window_days)


@dataclass
class WeightedAnalysisPreferenceReport:
    """Totals of weighted analysis preferences by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_weighted_analysis_preference_report(
    title: str,
    items: list[WeightedAnalysisPreference],
    clock: Clock,
) -> WeightedAnalysisPreferenceReport:
    groups: dict[str, list[WeightedAnalysisPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedAnalysisPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return WeightedAnalysisPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedAnalysisPreferenceManager:
    """Moves weighted analysis preferences through their life cycle and keeps a journal of what it did."""

    store: WeightedAnalysisPreferenceStore
    validator: WeightedAnalysisPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: WeightedAnalysisPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted analysis preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedAnalysisPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted analysis preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedAnalysisPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted analysis preference {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_analysis_preference_manager(
    store: WeightedAnalysisPreferenceStore,
    clock: Clock,
) -> WeightedAnalysisPreferenceManager:
    return WeightedAnalysisPreferenceManager(
        store=store,
        validator=default_weighted_analysis_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_analysis_preference_engine(),
    )


def normalize_weighted_analysis_preference_code(code: str) -> str:
    """Puts a weighted analysis preference code in its canonical WAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WAP-"):
        return clean
    return f"WAP-{clean.replace(' ', '-')}"


def weighted_analysis_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_analysis_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10193.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10193.0:
            break
        spent += amount
        accepted += 1
    return accepted
