"""Classification preferences: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.entry.certification_claim import (
    CertificationClaim,
    certification_claim_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationPreferenceStatus(StrEnum):
    """Where a classification preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ClassificationPreference:
    """One classification preference, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    accuracy: float
    attributes: dict[str, str]
    locale: str
    status: ClassificationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ClassificationPreferenceStatus) -> bool:
        match self.status:
            case ClassificationPreferenceStatus.OPEN:
                match next_:
                    case ClassificationPreferenceStatus.REOPENED:
                        return True
                return False
            case ClassificationPreferenceStatus.IN_REVIEW:
                return next_ == ClassificationPreferenceStatus.REOPENED or next_ == ClassificationPreferenceStatus.ARCHIVED
            case ClassificationPreferenceStatus.RESOLVED:
                match next_:
                    case ClassificationPreferenceStatus.REOPENED | ClassificationPreferenceStatus.ARCHIVED:
                        return True
                return False
            case ClassificationPreferenceStatus.REOPENED:
                return next_ == ClassificationPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: ClassificationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> ClassificationPreference:
        return ClassificationPreference(
            code=self.code,
            title=self.title,
            currency=self.currency,
            accuracy=self.accuracy,
            attributes=self.attributes,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_classification_preference(code: str, title: str) -> ClassificationPreference:
    """Starts a classification preference in status open."""
    return ClassificationPreference(
        code=code,
        title=title,
        currency="",
        accuracy=0.0,
        attributes={},
        locale="",
        status=ClassificationPreferenceStatus.OPEN,
    )


class ClassificationPreferenceRule(Protocol):
    """A rule a classification preference must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationPreference) -> list[str]: ...


@dataclass
class ClassificationPreferenceRequiredTitleRule:
    message: str

    def check(self, item: ClassificationPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationPreferenceRequiredCurrencyRule:
    message: str

    def check(self, item: ClassificationPreference) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: ClassificationPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationPreferenceAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationPreference) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationPreferenceCurrencyLengthRule:
    max_length: int

    def check(self, item: ClassificationPreference) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationPreferenceValidator:
    """Runs every rule of a classification preference."""

    rules: list[ClassificationPreferenceRule]

    def validate(self, item: ClassificationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_preference_validator() -> ClassificationPreferenceValidator:
    return ClassificationPreferenceValidator(
        rules=[ClassificationPreferenceRequiredTitleRule(message="classification preference needs this field"), ClassificationPreferenceCodeLengthRule(max_length=86400), ClassificationPreferenceRequiredCurrencyRule(message="classification preference needs this field"), ClassificationPreferenceTitleLengthRule(max_length=80), ClassificationPreferenceAccuracyRangeRule(min=2.4, max=1402.4), ClassificationPreferenceCurrencyLengthRule(max_length=1000)],
    )


class ClassificationPreferenceStore(Protocol):
    """Keeps classification preferences by code."""

    def find(self, code: str) -> ClassificationPreference | None: ...

    def save(self, item: ClassificationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationPreference]: ...


@dataclass
class MemoryClassificationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationPreference]
    order: list[str]

    def find(self, code: str) -> ClassificationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationPreference) -> None:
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

    def list(self) -> list[ClassificationPreference]:
        out: list[ClassificationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_preference_store() -> ClassificationPreferenceStore:
    return MemoryClassificationPreferenceStore(items={}, order=[])


@dataclass
class CachedClassificationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationPreferenceStore
    entries: dict[str, ClassificationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationPreference]:
        return self.inner.list()


def new_cached_classification_preference_store(
    inner: MemoryClassificationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ClassificationPreferenceStore:
    return CachedClassificationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationPreferenceQuery:
    """Selects classification preferences. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationPreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationPreference]) -> list[ClassificationPreference]:
        matched: list[ClassificationPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_preferences(
    store: ClassificationPreferenceStore,
    query: ClassificationPreferenceQuery,
) -> list[ClassificationPreference]:
    return query.apply(store.list())


class ClassificationPreferenceFactor(Protocol):
    """One step of the classification preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationPreference, value: float) -> float: ...


@dataclass
class RoundingClassificationPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredClassificationPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedClassificationPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ClassificationPreferenceEngine:
    """Runs the classification preference steps in order and keeps a trace of each."""

    steps: list[ClassificationPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationPreference) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ClassificationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_preference_engine(flags: Registry) -> ClassificationPreferenceEngine:
    return ClassificationPreferenceEngine(
        steps=[RoundingClassificationPreferenceAdjuster(step=0.25), TieredClassificationPreferenceAdjuster(bounds=[529.0, 9932.0], rates=[0.85, 1.14]), FlaggedClassificationPreferenceAdjuster(flags=flags, flag="classification-preference-pending", percent=2.0)],
        trace=[],
        floor=0.3,
        ceiling=13052.1,
    )


@dataclass
class ClassificationPreferenceReport:
    """Totals of classification preferences by locale."""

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


def build_classification_preference_report(
    title: str,
    items: list[ClassificationPreference],
    clock: Clock,
) -> ClassificationPreferenceReport:
    groups: dict[str, list[ClassificationPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ClassificationPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_classification_preference_code(code: str) -> str:
    """Puts a classification preference code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"


def classify_classification_preference(score: float) -> str:
    """Names the band a classification preference score falls in."""
    if score < 14.9:
        return "elevated"
    if score < 29.9:
        return "watch"
    if score < 57.7:
        return "critical"
    if score < 60.2:
        return "low"
    return "medium"


def classification_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_classification_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_certification_claims_for_preference(items: list[CertificationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_classification_preferences_from_claim(items: list[CertificationClaim]) -> list[ClassificationPreference]:
    out: list[ClassificationPreference] = []
    for item in items:
        derived = new_classification_preference(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_classification_preference(item: ClassificationPreference) -> float:
    return certification_claim_weight(4, True)
