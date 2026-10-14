"""Strict feature view agreements: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictFeatureViewAgreementStatus(StrEnum):
    """Where a strict feature view agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictFeatureViewAgreement:
    """The record of a strict feature view agreement and its current status."""

    code: str
    label: str
    category: str
    contact_email: str
    tags: list[str]
    score: float
    status: StrictFeatureViewAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictFeatureViewAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictFeatureViewAgreementStatus) -> bool:
        match self.status:
            case StrictFeatureViewAgreementStatus.REQUESTED:
                return next_ == StrictFeatureViewAgreementStatus.REVOKED or next_ == StrictFeatureViewAgreementStatus.EXPIRED
            case StrictFeatureViewAgreementStatus.GRANTED:
                return next_ == StrictFeatureViewAgreementStatus.EXPIRED
            case StrictFeatureViewAgreementStatus.REVOKED:
                return next_ == StrictFeatureViewAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: StrictFeatureViewAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict feature view agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> StrictFeatureViewAgreement:
        return StrictFeatureViewAgreement(
            code=self.code,
            label=self.label,
            category=self.category,
            contact_email=self.contact_email,
            tags=self.tags,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_feature_view_agreement(code: str, label: str) -> StrictFeatureViewAgreement:
    """Starts a strict feature view agreement in status requested."""
    return StrictFeatureViewAgreement(
        code=code,
        label=label,
        category="",
        contact_email="",
        tags=[],
        score=0.0,
        status=StrictFeatureViewAgreementStatus.REQUESTED,
    )


class StrictFeatureViewAgreementRule(Protocol):
    """A rule a strict feature view agreement must pass. Check returns its problems, or none."""

    def check(self, item: StrictFeatureViewAgreement) -> list[str]: ...


@dataclass
class StrictFeatureViewAgreementRequiredCodeRule:
    message: str

    def check(self, item: StrictFeatureViewAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictFeatureViewAgreementCategoryLengthRule:
    max_length: int

    def check(self, item: StrictFeatureViewAgreement) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictFeatureViewAgreementRequiredLabelRule:
    message: str

    def check(self, item: StrictFeatureViewAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictFeatureViewAgreementLabelLengthRule:
    max_length: int

    def check(self, item: StrictFeatureViewAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictFeatureViewAgreementValidator:
    """Runs every rule of a strict feature view agreement."""

    rules: list[StrictFeatureViewAgreementRule]

    def validate(self, item: StrictFeatureViewAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictFeatureViewAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictFeatureViewAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_feature_view_agreement_validator() -> StrictFeatureViewAgreementValidator:
    return StrictFeatureViewAgreementValidator(
        rules=[StrictFeatureViewAgreementRequiredCodeRule(message="strict feature view agreement needs a value"), StrictFeatureViewAgreementCategoryLengthRule(max_length=32), StrictFeatureViewAgreementRequiredLabelRule(message="strict feature view agreement needs this field"), StrictFeatureViewAgreementLabelLengthRule(max_length=16)],
    )


class StrictFeatureViewAgreementStore(Protocol):
    """Keeps strict feature view agreements by code."""

    def find(self, code: str) -> StrictFeatureViewAgreement | None: ...

    def save(self, item: StrictFeatureViewAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictFeatureViewAgreement]: ...


@dataclass
class MemoryStrictFeatureViewAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictFeatureViewAgreement]
    order: list[str]

    def find(self, code: str) -> StrictFeatureViewAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictFeatureViewAgreement) -> None:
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

    def list(self) -> list[StrictFeatureViewAgreement]:
        out: list[StrictFeatureViewAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_feature_view_agreement_store() -> StrictFeatureViewAgreementStore:
    return MemoryStrictFeatureViewAgreementStore(items={}, order=[])


@dataclass
class CachedStrictFeatureViewAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictFeatureViewAgreementStore
    entries: dict[str, StrictFeatureViewAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictFeatureViewAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictFeatureViewAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictFeatureViewAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictFeatureViewAgreement]:
        return self.inner.list()


def new_cached_strict_feature_view_agreement_store(
    inner: MemoryStrictFeatureViewAgreementStore,
    ttl: int,
    clock: Clock,
) -> StrictFeatureViewAgreementStore:
    return CachedStrictFeatureViewAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictFeatureViewAgreementQuery:
    """Selects strict feature view agreements. Empty fields match all."""

    category: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictFeatureViewAgreement) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictFeatureViewAgreement]) -> list[StrictFeatureViewAgreement]:
        matched: list[StrictFeatureViewAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_feature_view_agreements(
    store: StrictFeatureViewAgreementStore,
    query: StrictFeatureViewAgreementQuery,
) -> list[StrictFeatureViewAgreement]:
    return query.apply(store.list())


class StrictFeatureViewAgreementFactor(Protocol):
    """One step of the strict feature view agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictFeatureViewAgreement, value: float) -> float: ...


@dataclass
class CategoryStrictFeatureViewAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StrictFeatureViewAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumStrictFeatureViewAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictFeatureViewAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictFeatureViewAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictFeatureViewAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStrictFeatureViewAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictFeatureViewAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictFeatureViewAgreementEngine:
    """Runs the strict feature view agreement steps in order and keeps a trace of each."""

    steps: list[StrictFeatureViewAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictFeatureViewAgreement) -> float:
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

    def evaluate_all(self, items: list[StrictFeatureViewAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_feature_view_agreement_engine() -> StrictFeatureViewAgreementEngine:
    return StrictFeatureViewAgreementEngine(
        steps=[CategoryStrictFeatureViewAgreementAdjuster(factors={"north": 1.36, "west": 1.04}), MinimumStrictFeatureViewAgreementAdjuster(minimum=27.2), RoundingStrictFeatureViewAgreementAdjuster(step=0.25), PercentStrictFeatureViewAgreementAdjuster(percent=-19.1)],
        trace=[],
        floor=3.1,
        ceiling=60058.1,
    )


@dataclass
class StrictFeatureViewAgreementView:
    """How screens and exports show a strict feature view agreement."""

    code_text: str
    label_text: str
    category: str
    contact_email: str
    score: str
    status_label: str


def to_strict_feature_view_agreement_view(item: StrictFeatureViewAgreement) -> StrictFeatureViewAgreementView:
    return StrictFeatureViewAgreementView(
        code_text=truncate(item.code, 40),
        label_text=truncate(item.label, 40),
        category=truncate(item.category, 120),
        contact_email=truncate(item.contact_email, 40),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_feature_view_agreement_views(
    items: list[StrictFeatureViewAgreement],
) -> list[StrictFeatureViewAgreementView]:
    views: list[StrictFeatureViewAgreementView] = []
    for item in items:
        views.append(to_strict_feature_view_agreement_view(item))
    return views


def sum_strict_feature_view_agreement_view(view: StrictFeatureViewAgreementView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class StrictFeatureViewAgreementCoordinator:
    """Moves strict feature view agreements through their life cycle and keeps a journal of what it did."""

    store: StrictFeatureViewAgreementStore
    validator: StrictFeatureViewAgreementValidator
    clock: Clock
    journal: list[str]
    engine: StrictFeatureViewAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict feature view agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictFeatureViewAgreementStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict feature view agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictFeatureViewAgreementStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict feature view agreement {code} not found")
        result = self.engine.evaluate(item)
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


def new_strict_feature_view_agreement_coordinator(
    store: StrictFeatureViewAgreementStore,
    clock: Clock,
) -> StrictFeatureViewAgreementCoordinator:
    return StrictFeatureViewAgreementCoordinator(
        store=store,
        validator=default_strict_feature_view_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_feature_view_agreement_engine(),
    )


def strict_feature_view_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97002.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97002.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_feature_view_agreement(score: float) -> str:
    """Names the band a strict feature view agreement score falls in."""
    if score < 8.7:
        return "low"
    if score < 88.3:
        return "critical"
    return "elevated"


def normalize_strict_feature_view_agreement_code(code: str) -> str:
    """Puts a strict feature view agreement code in its canonical SFVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SFVA-"):
        return clean
    return f"SFVA-{clean.replace(' ', '-')}"
