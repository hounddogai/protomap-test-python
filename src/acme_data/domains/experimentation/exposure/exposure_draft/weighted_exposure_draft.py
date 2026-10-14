"""Weighted exposure drafts: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.review.experiment_batch import (
    ExperimentBatch,
    experiment_batch_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedExposureDraftStatus(StrEnum):
    """Where a weighted exposure draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedExposureDraft:
    """One weighted exposure draft, with what the planners need to act on it."""

    code: str
    name: str
    contact_email: str
    schema_version: int
    locale: str
    title: str
    ceiling: float
    maximum: float
    status: WeightedExposureDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExposureDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedExposureDraftStatus) -> bool:
        match self.status:
            case WeightedExposureDraftStatus.OPEN:
                return next_ == WeightedExposureDraftStatus.REOPENED
            case WeightedExposureDraftStatus.IN_REVIEW:
                return next_ == WeightedExposureDraftStatus.REOPENED or next_ == WeightedExposureDraftStatus.ARCHIVED
            case WeightedExposureDraftStatus.RESOLVED:
                match next_:
                    case WeightedExposureDraftStatus.ARCHIVED:
                        return True
                return False
            case WeightedExposureDraftStatus.REOPENED:
                return next_ == WeightedExposureDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedExposureDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted exposure draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(self.ceiling * self.maximum, 2)

    def copy(self) -> WeightedExposureDraft:
        return WeightedExposureDraft(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            schema_version=self.schema_version,
            locale=self.locale,
            title=self.title,
            ceiling=self.ceiling,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_exposure_draft(code: str, name: str) -> WeightedExposureDraft:
    """Starts a weighted exposure draft in status open."""
    return WeightedExposureDraft(
        code=code,
        name=name,
        contact_email="",
        schema_version=0,
        locale="",
        title="",
        ceiling=0.0,
        maximum=0.0,
        status=WeightedExposureDraftStatus.OPEN,
    )


class WeightedExposureDraftRule(Protocol):
    """A rule a weighted exposure draft must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExposureDraft) -> list[str]: ...


@dataclass
class WeightedExposureDraftRequiredNameRule:
    message: str

    def check(self, item: WeightedExposureDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExposureDraftLocaleLengthRule:
    max_length: int

    def check(self, item: WeightedExposureDraft) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureDraftRequiredCodeRule:
    message: str

    def check(self, item: WeightedExposureDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExposureDraftValidator:
    """Runs every rule of a weighted exposure draft."""

    rules: list[WeightedExposureDraftRule]

    def validate(self, item: WeightedExposureDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExposureDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExposureDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_exposure_draft_validator() -> WeightedExposureDraftValidator:
    return WeightedExposureDraftValidator(
        rules=[WeightedExposureDraftRequiredNameRule(message="weighted exposure draft needs this field"), WeightedExposureDraftLocaleLengthRule(max_length=16), WeightedExposureDraftRequiredCodeRule(message="weighted exposure draft needs an entry")],
    )


class WeightedExposureDraftStore(Protocol):
    """Keeps weighted exposure drafts by code."""

    def find(self, code: str) -> WeightedExposureDraft | None: ...

    def save(self, item: WeightedExposureDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExposureDraft]: ...


@dataclass
class MemoryWeightedExposureDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExposureDraft]
    order: list[str]

    def find(self, code: str) -> WeightedExposureDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExposureDraft) -> None:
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

    def list(self) -> list[WeightedExposureDraft]:
        out: list[WeightedExposureDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_exposure_draft_store() -> WeightedExposureDraftStore:
    return MemoryWeightedExposureDraftStore(items={}, order=[])


@dataclass
class CachedWeightedExposureDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExposureDraftStore
    entries: dict[str, WeightedExposureDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExposureDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExposureDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExposureDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExposureDraft]:
        return self.inner.list()


def new_cached_weighted_exposure_draft_store(
    inner: MemoryWeightedExposureDraftStore,
    ttl: int,
    clock: Clock,
) -> WeightedExposureDraftStore:
    return CachedWeightedExposureDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExposureDraftQuery:
    """Selects weighted exposure drafts. Empty fields match all."""

    locale: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExposureDraft) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExposureDraft]) -> list[WeightedExposureDraft]:
        matched: list[WeightedExposureDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_exposure_drafts(
    store: WeightedExposureDraftStore,
    query: WeightedExposureDraftQuery,
) -> list[WeightedExposureDraft]:
    return query.apply(store.list())


class WeightedExposureDraftModifier(Protocol):
    """One step of the weighted exposure draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExposureDraft, value: float) -> float: ...


@dataclass
class FlaggedWeightedExposureDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExposureDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleWeightedExposureDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: WeightedExposureDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedExposureDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedExposureDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedExposureDraftMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: WeightedExposureDraft, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class CapWeightedExposureDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExposureDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedExposureDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExposureDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedExposureDraftEngine:
    """Runs the weighted exposure draft steps in order and keeps a trace of each."""

    steps: list[WeightedExposureDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedExposureDraft) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedExposureDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_exposure_draft_engine(flags: Registry) -> WeightedExposureDraftEngine:
    return WeightedExposureDraftEngine(
        steps=[FlaggedWeightedExposureDraftAdjuster(flags=flags, flag="weighted-exposure-draft-tiered", percent=-8.9), LocaleWeightedExposureDraftAdjuster(factors={"east": 1.05, "south": 1.04}), TieredWeightedExposureDraftAdjuster(bounds=[1980.0, 2317.0, 3197.0], rates=[0.9, 1.14, 0.81]), WeightedExposureDraftMaximumOffsetAdjuster(weight=0.08), CapWeightedExposureDraftAdjuster(cap=10149.0), PercentWeightedExposureDraftAdjuster(percent=1.5)],
        trace=[],
        floor=2.5,
        ceiling=41403.0,
    )


@dataclass
class WeightedExposureDraftView:
    """How screens and exports show a weighted exposure draft."""

    code_text: str
    name: str
    contact_email_text: str
    schema_version_text: str
    locale: str
    title_text: str
    ceiling: str
    maximum_text: str
    status_label: str


def to_weighted_exposure_draft_view(item: WeightedExposureDraft) -> WeightedExposureDraftView:
    return WeightedExposureDraftView(
        code_text=item.code,
        name=truncate(item.name, 80),
        contact_email_text=item.contact_email,
        schema_version_text=str(item.schema_version),
        locale=item.locale,
        title_text=item.title,
        ceiling=format(item.ceiling, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_exposure_draft_views(items: list[WeightedExposureDraft]) -> list[WeightedExposureDraftView]:
    views: list[WeightedExposureDraftView] = []
    for item in items:
        views.append(to_weighted_exposure_draft_view(item))
    return views


def sum_weighted_exposure_draft_view(view: WeightedExposureDraftView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_ceiling = float(view.ceiling)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_schema_version) + parsed_ceiling + parsed_maximum


@dataclass
class WeightedExposureDraftReport:
    """Totals of weighted exposure drafts by locale."""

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


def build_weighted_exposure_draft_report(
    title: str,
    items: list[WeightedExposureDraft],
    clock: Clock,
) -> WeightedExposureDraftReport:
    groups: dict[str, list[WeightedExposureDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedExposureDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return WeightedExposureDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedExposureDraftCoordinator:
    """Moves weighted exposure drafts through their life cycle and keeps a journal of what it did."""

    store: WeightedExposureDraftStore
    validator: WeightedExposureDraftValidator
    clock: Clock
    journal: list[str]
    engine: WeightedExposureDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted exposure draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedExposureDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted exposure draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedExposureDraftStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted exposure draft {code} not found")
        result = self.engine.compute(item)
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


def new_weighted_exposure_draft_coordinator(
    store: WeightedExposureDraftStore,
    clock: Clock,
    flags: Registry,
) -> WeightedExposureDraftCoordinator:
    return WeightedExposureDraftCoordinator(
        store=store,
        validator=default_weighted_exposure_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_exposure_draft_engine(flags),
    )


def normalize_weighted_exposure_draft_code(code: str) -> str:
    """Puts a weighted exposure draft code in its canonical WED- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WED-"):
        return clean
    return f"WED-{clean.replace(' ', '-')}"


def merge_weighted_exposure_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_experiment_batches_for_draft(items: list[ExperimentBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_weighted_exposure_drafts_from_batch(items: list[ExperimentBatch]) -> list[WeightedExposureDraft]:
    out: list[WeightedExposureDraft] = []
    for item in items:
        derived = new_weighted_exposure_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_weighted_exposure_draft(item: WeightedExposureDraft) -> float:
    return experiment_batch_weight(2, True)
