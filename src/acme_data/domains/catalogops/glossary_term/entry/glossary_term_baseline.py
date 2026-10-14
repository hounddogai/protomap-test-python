"""Glossary term baselines: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.mapping.certification_mapping import classify_certification_mapping
from acme_data.domains.catalogops.certification.mapping.rolling_certification_manifest import (
    RollingCertificationManifest,
)
from acme_data.domains.catalogops.steward.threshold.steward_threshold import steward_threshold_weight
from acme_data.domains.catalogops.steward.threshold.tiered_steward_milestone import TieredStewardMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermBaselineStatus(StrEnum):
    """Where a glossary term baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlossaryTermBaseline:
    """A glossary term baseline. Its code is unique within a tenant."""

    code: str
    label: str
    discount: float
    dataset_id: str
    country: str
    duration_minutes: int
    status: GlossaryTermBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermBaselineStatus) -> bool:
        match self.status:
            case GlossaryTermBaselineStatus.DRAFT:
                return next_ == GlossaryTermBaselineStatus.PENDING or next_ == GlossaryTermBaselineStatus.ACTIVE
            case GlossaryTermBaselineStatus.PENDING:
                match next_:
                    case GlossaryTermBaselineStatus.SUSPENDED | GlossaryTermBaselineStatus.CLOSED:
                        return True
                return False
            case GlossaryTermBaselineStatus.ACTIVE:
                return next_ == GlossaryTermBaselineStatus.SUSPENDED
            case GlossaryTermBaselineStatus.SUSPENDED:
                match next_:
                    case GlossaryTermBaselineStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(float(self.duration_minutes) - self.discount, 2)

    def copy(self) -> GlossaryTermBaseline:
        return GlossaryTermBaseline(
            code=self.code,
            label=self.label,
            discount=self.discount,
            dataset_id=self.dataset_id,
            country=self.country,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_glossary_term_baseline(code: str, label: str) -> GlossaryTermBaseline:
    """Starts a glossary term baseline in status draft."""
    return GlossaryTermBaseline(
        code=code,
        label=label,
        discount=0.0,
        dataset_id="",
        country="",
        duration_minutes=0,
        status=GlossaryTermBaselineStatus.DRAFT,
    )


class GlossaryTermBaselineRule(Protocol):
    """A rule a glossary term baseline must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermBaseline) -> list[str]: ...


@dataclass
class GlossaryTermBaselineRequiredCountryRule:
    message: str

    def check(self, item: GlossaryTermBaseline) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermBaselineDatasetIdLengthRule:
    max_length: int

    def check(self, item: GlossaryTermBaseline) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermBaselineCountryLengthRule:
    max_length: int

    def check(self, item: GlossaryTermBaseline) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermBaselineDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermBaseline) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermBaselineRequiredLabelRule:
    message: str

    def check(self, item: GlossaryTermBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermBaselineRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermBaselineValidator:
    """Runs every rule of a glossary term baseline."""

    rules: list[GlossaryTermBaselineRule]

    def validate(self, item: GlossaryTermBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_baseline_validator() -> GlossaryTermBaselineValidator:
    return GlossaryTermBaselineValidator(
        rules=[GlossaryTermBaselineRequiredCountryRule(message="glossary term baseline needs a value"), GlossaryTermBaselineDatasetIdLengthRule(max_length=120), GlossaryTermBaselineCountryLengthRule(max_length=3600), GlossaryTermBaselineDurationMinutesRangeRule(min=255, max=3600), GlossaryTermBaselineRequiredLabelRule(message="glossary term baseline needs an entry"), GlossaryTermBaselineRequiredCodeRule(message="glossary term baseline needs an entry")],
    )


class GlossaryTermBaselineStore(Protocol):
    """Keeps glossary term baselines by code."""

    def find(self, code: str) -> GlossaryTermBaseline | None: ...

    def save(self, item: GlossaryTermBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermBaseline]: ...


@dataclass
class MemoryGlossaryTermBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermBaseline]
    order: list[str]

    def find(self, code: str) -> GlossaryTermBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermBaseline) -> None:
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

    def list(self) -> list[GlossaryTermBaseline]:
        out: list[GlossaryTermBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_baseline_store() -> GlossaryTermBaselineStore:
    return MemoryGlossaryTermBaselineStore(items={}, order=[])


@dataclass
class CachedGlossaryTermBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermBaselineStore
    entries: dict[str, GlossaryTermBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermBaseline]:
        return self.inner.list()


def new_cached_glossary_term_baseline_store(
    inner: MemoryGlossaryTermBaselineStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermBaselineStore:
    return CachedGlossaryTermBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermBaselineQuery:
    """Selects glossary term baselines. Empty fields match all."""

    country: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermBaseline) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermBaseline]) -> list[GlossaryTermBaseline]:
        matched: list[GlossaryTermBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_baselines(
    store: GlossaryTermBaselineStore,
    query: GlossaryTermBaselineQuery,
) -> list[GlossaryTermBaseline]:
    return query.apply(store.list())


class GlossaryTermBaselineFactor(Protocol):
    """One step of the glossary term baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermBaseline, value: float) -> float: ...


@dataclass
class TieredGlossaryTermBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlossaryTermBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlossaryTermBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryGlossaryTermBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlossaryTermBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlossaryTermBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlossaryTermBaselineEngine:
    """Runs the glossary term baseline steps in order and keeps a trace of each."""

    steps: list[GlossaryTermBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlossaryTermBaseline) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[GlossaryTermBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_glossary_term_baseline_engine() -> GlossaryTermBaselineEngine:
    return GlossaryTermBaselineEngine(
        steps=[TieredGlossaryTermBaselineAdjuster(bounds=[959.0, 6918.0, 7297.0, 9156.0], rates=[1.16, 1.2, 1.14, 0.83]), MinimumGlossaryTermBaselineAdjuster(minimum=49.1), CapGlossaryTermBaselineAdjuster(cap=47948.0), CountryGlossaryTermBaselineAdjuster(factors={"east": 0.94, "south": 1.1, "online": 1.14}), RoundingGlossaryTermBaselineAdjuster(step=0.5)],
        trace=[],
        floor=1.3,
        ceiling=36962.8,
    )


@dataclass
class GlossaryTermBaselineView:
    """How screens and exports show a glossary term baseline."""

    code: str
    label: str
    discount: str
    dataset_id: str
    country: str
    duration_minutes: str
    status_label: str


def to_glossary_term_baseline_view(item: GlossaryTermBaseline) -> GlossaryTermBaselineView:
    return GlossaryTermBaselineView(
        code=truncate(item.code, 64),
        label=item.label,
        discount=format(item.discount, ".2f"),
        dataset_id=item.dataset_id,
        country=item.country,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_baseline_views(items: list[GlossaryTermBaseline]) -> list[GlossaryTermBaselineView]:
    views: list[GlossaryTermBaselineView] = []
    for item in items:
        views.append(to_glossary_term_baseline_view(item))
    return views


def sum_glossary_term_baseline_view(view: GlossaryTermBaselineView) -> float:
    parsed_discount = float(view.discount)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_discount + float(parsed_duration_minutes)


@dataclass
class GlossaryTermBaselineReport:
    """Totals of glossary term baselines by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_glossary_term_baseline_report(
    title: str,
    items: list[GlossaryTermBaseline],
    clock: Clock,
) -> GlossaryTermBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermBaselineWorkflow:
    """Moves glossary term baselines through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermBaselineStore
    validator: GlossaryTermBaselineValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term baseline {code} not found")
        result = self.engine.price(item)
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


def new_glossary_term_baseline_workflow(
    store: GlossaryTermBaselineStore,
    clock: Clock,
) -> GlossaryTermBaselineWorkflow:
    return GlossaryTermBaselineWorkflow(
        store=store,
        validator=default_glossary_term_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_baseline_engine(),
    )


def merge_glossary_term_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_glossary_term_baseline(score: float) -> str:
    """Names the band a glossary term baseline score falls in."""
    if score < 24.7:
        return "ok"
    if score < 86.2:
        return "high"
    return "minimal"


def glossary_term_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_rolling_certification_manifests_for_baseline(
    items: list[RollingCertificationManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_glossary_term_baselines_from_manifest(
    items: list[RollingCertificationManifest],
) -> list[GlossaryTermBaseline]:
    out: list[GlossaryTermBaseline] = []
    for item in items:
        derived = new_glossary_term_baseline(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_glossary_term_baseline(item: GlossaryTermBaseline) -> str:
    return classify_certification_mapping(item.projected_value())


def summarize_tiered_steward_milestones_for_baseline(items: list[TieredStewardMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_glossary_term_baselines_from_milestone(
    items: list[TieredStewardMilestone],
) -> list[GlossaryTermBaseline]:
    out: list[GlossaryTermBaseline] = []
    for item in items:
        derived = new_glossary_term_baseline(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_glossary_term_baseline(item: GlossaryTermBaseline) -> float:
    return steward_threshold_weight(7, True)
