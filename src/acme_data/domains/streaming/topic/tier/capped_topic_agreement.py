"""Capped topic agreements: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedTopicAgreementStatus(StrEnum):
    """Where a capped topic agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedTopicAgreement:
    """A capped topic agreement as the topic team keeps it."""

    code: str
    label: str
    timezone: str
    locale: str
    version: int
    created_at: int
    category: str
    cost: float
    row_count: int
    reviewer: str
    revision: int
    status: CappedTopicAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTopicAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedTopicAgreementStatus) -> bool:
        match self.status:
            case CappedTopicAgreementStatus.OPEN:
                return next_ == CappedTopicAgreementStatus.RESOLVED or next_ == CappedTopicAgreementStatus.ARCHIVED
            case CappedTopicAgreementStatus.IN_REVIEW:
                match next_:
                    case CappedTopicAgreementStatus.RESOLVED:
                        return True
                return False
            case CappedTopicAgreementStatus.RESOLVED:
                match next_:
                    case CappedTopicAgreementStatus.REOPENED | CappedTopicAgreementStatus.ARCHIVED:
                        return True
                return False
            case CappedTopicAgreementStatus.REOPENED:
                return next_ == CappedTopicAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedTopicAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped topic agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.revision) * float(self.row_count), 2)

    def copy(self) -> CappedTopicAgreement:
        return CappedTopicAgreement(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            locale=self.locale,
            version=self.version,
            created_at=self.created_at,
            category=self.category,
            cost=self.cost,
            row_count=self.row_count,
            reviewer=self.reviewer,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_topic_agreement(code: str, label: str) -> CappedTopicAgreement:
    """Starts a capped topic agreement in status open."""
    return CappedTopicAgreement(
        code=code,
        label=label,
        timezone="",
        locale="",
        version=0,
        created_at=0,
        category="",
        cost=0.0,
        row_count=0,
        reviewer="",
        revision=0,
        status=CappedTopicAgreementStatus.OPEN,
    )


class CappedTopicAgreementRule(Protocol):
    """A rule a capped topic agreement must pass. Check returns its problems, or none."""

    def check(self, item: CappedTopicAgreement) -> list[str]: ...


@dataclass
class CappedTopicAgreementLocaleLengthRule:
    max_length: int

    def check(self, item: CappedTopicAgreement) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTopicAgreementVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedTopicAgreement) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CappedTopicAgreementRequiredTimezoneRule:
    message: str

    def check(self, item: CappedTopicAgreement) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTopicAgreementValidator:
    """Runs every rule of a capped topic agreement."""

    rules: list[CappedTopicAgreementRule]

    def validate(self, item: CappedTopicAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedTopicAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedTopicAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_topic_agreement_validator() -> CappedTopicAgreementValidator:
    return CappedTopicAgreementValidator(
        rules=[CappedTopicAgreementLocaleLengthRule(max_length=1000), CappedTopicAgreementVersionRangeRule(min=16, max=255), CappedTopicAgreementRequiredTimezoneRule(message="capped topic agreement needs this field")],
    )


class CappedTopicAgreementStore(Protocol):
    """Keeps capped topic agreements by code."""

    def find(self, code: str) -> CappedTopicAgreement | None: ...

    def save(self, item: CappedTopicAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedTopicAgreement]: ...


@dataclass
class MemoryCappedTopicAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedTopicAgreement]
    order: list[str]

    def find(self, code: str) -> CappedTopicAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedTopicAgreement) -> None:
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

    def list(self) -> list[CappedTopicAgreement]:
        out: list[CappedTopicAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_topic_agreement_store() -> CappedTopicAgreementStore:
    return MemoryCappedTopicAgreementStore(items={}, order=[])


@dataclass
class CachedCappedTopicAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedTopicAgreementStore
    entries: dict[str, CappedTopicAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedTopicAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedTopicAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedTopicAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedTopicAgreement]:
        return self.inner.list()


def new_cached_capped_topic_agreement_store(
    inner: MemoryCappedTopicAgreementStore,
    ttl: int,
    clock: Clock,
) -> CappedTopicAgreementStore:
    return CachedCappedTopicAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedTopicAgreementQuery:
    """Selects capped topic agreements. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedTopicAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedTopicAgreement]) -> list[CappedTopicAgreement]:
        matched: list[CappedTopicAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_topic_agreements(
    store: CappedTopicAgreementStore,
    query: CappedTopicAgreementQuery,
) -> list[CappedTopicAgreement]:
    return query.apply(store.list())


class CappedTopicAgreementStep(Protocol):
    """One step of the capped topic agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedTopicAgreement, value: float) -> float: ...


@dataclass
class CapCappedTopicAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedTopicAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCappedTopicAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedTopicAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCappedTopicAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedTopicAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCappedTopicAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedTopicAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedTopicAgreementEngine:
    """Runs the capped topic agreement steps in order and keeps a trace of each."""

    steps: list[CappedTopicAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedTopicAgreement) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedTopicAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_topic_agreement_engine() -> CappedTopicAgreementEngine:
    return CappedTopicAgreementEngine(
        steps=[CapCappedTopicAgreementAdjuster(cap=22166.0), TieredCappedTopicAgreementAdjuster(bounds=[2986.0, 7922.0], rates=[1.09, 0.93]), RoundingCappedTopicAgreementAdjuster(step=0.1), MinimumCappedTopicAgreementAdjuster(minimum=38.7)],
        trace=[],
        floor=2.3,
        ceiling=29569.4,
    )


@dataclass
class CappedTopicAgreementReport:
    """Totals of capped topic agreements by locale."""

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


def build_capped_topic_agreement_report(
    title: str,
    items: list[CappedTopicAgreement],
    clock: Clock,
) -> CappedTopicAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedTopicAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedTopicAgreementService:
    """Moves capped topic agreements through their life cycle and keeps a journal of what it did."""

    store: CappedTopicAgreementStore
    validator: CappedTopicAgreementValidator
    clock: Clock
    journal: list[str]
    engine: CappedTopicAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped topic agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedTopicAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped topic agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedTopicAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped topic agreement {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_topic_agreement_service(
    store: CappedTopicAgreementStore,
    clock: Clock,
) -> CappedTopicAgreementService:
    return CappedTopicAgreementService(
        store=store,
        validator=default_capped_topic_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_topic_agreement_engine(),
    )


def normalize_capped_topic_agreement_code(code: str) -> str:
    """Puts a capped topic agreement code in its canonical CTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CTA-"):
        return clean
    return f"CTA-{clean.replace(' ', '-')}"


def capped_topic_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
