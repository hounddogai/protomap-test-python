"""Seasonal schema agreements: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalSchemaAgreementStatus(StrEnum):
    """Where a seasonal schema agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalSchemaAgreement:
    """A seasonal schema agreement. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    ratio: float
    summary: str
    reviewer: str
    expires_at: int
    capacity: int
    timezone: str
    status: SeasonalSchemaAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSchemaAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSchemaAgreementStatus) -> bool:
        match self.status:
            case SeasonalSchemaAgreementStatus.REQUESTED:
                match next_:
                    case SeasonalSchemaAgreementStatus.REVOKED | SeasonalSchemaAgreementStatus.EXPIRED:
                        return True
                return False
            case SeasonalSchemaAgreementStatus.GRANTED:
                return next_ == SeasonalSchemaAgreementStatus.EXPIRED
            case SeasonalSchemaAgreementStatus.REVOKED:
                match next_:
                    case SeasonalSchemaAgreementStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalSchemaAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal schema agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_value(self) -> float:
        return round(float(self.capacity) - float(self.expires_at), 2)

    def copy(self) -> SeasonalSchemaAgreement:
        return SeasonalSchemaAgreement(
            code=self.code,
            title=self.title,
            weight=self.weight,
            ratio=self.ratio,
            summary=self.summary,
            reviewer=self.reviewer,
            expires_at=self.expires_at,
            capacity=self.capacity,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_schema_agreement(code: str, title: str) -> SeasonalSchemaAgreement:
    """Starts a seasonal schema agreement in status requested."""
    return SeasonalSchemaAgreement(
        code=code,
        title=title,
        weight=0.0,
        ratio=0.0,
        summary="",
        reviewer="",
        expires_at=0,
        capacity=0,
        timezone="",
        status=SeasonalSchemaAgreementStatus.REQUESTED,
    )


class SeasonalSchemaAgreementRule(Protocol):
    """A rule a seasonal schema agreement must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSchemaAgreement) -> list[str]: ...


@dataclass
class SeasonalSchemaAgreementReviewerLengthRule:
    max_length: int

    def check(self, item: SeasonalSchemaAgreement) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSchemaAgreementRequiredTitleRule:
    message: str

    def check(self, item: SeasonalSchemaAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSchemaAgreementCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalSchemaAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalSchemaAgreementCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalSchemaAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSchemaAgreementSummaryLengthRule:
    max_length: int

    def check(self, item: SeasonalSchemaAgreement) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSchemaAgreementValidator:
    """Runs every rule of a seasonal schema agreement."""

    rules: list[SeasonalSchemaAgreementRule]

    def validate(self, item: SeasonalSchemaAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalSchemaAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSchemaAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_schema_agreement_validator() -> SeasonalSchemaAgreementValidator:
    return SeasonalSchemaAgreementValidator(
        rules=[SeasonalSchemaAgreementReviewerLengthRule(max_length=64), SeasonalSchemaAgreementRequiredTitleRule(message="seasonal schema agreement needs this field"), SeasonalSchemaAgreementCodePrefixRule(prefix="REF"), SeasonalSchemaAgreementCodeLengthRule(max_length=1000), SeasonalSchemaAgreementSummaryLengthRule(max_length=80)],
    )


class SeasonalSchemaAgreementStore(Protocol):
    """Keeps seasonal schema agreements by code."""

    def find(self, code: str) -> SeasonalSchemaAgreement | None: ...

    def save(self, item: SeasonalSchemaAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSchemaAgreement]: ...


@dataclass
class MemorySeasonalSchemaAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSchemaAgreement]
    order: list[str]

    def find(self, code: str) -> SeasonalSchemaAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSchemaAgreement) -> None:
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

    def list(self) -> list[SeasonalSchemaAgreement]:
        out: list[SeasonalSchemaAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_schema_agreement_store() -> SeasonalSchemaAgreementStore:
    return MemorySeasonalSchemaAgreementStore(items={}, order=[])


@dataclass
class CachedSeasonalSchemaAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSchemaAgreementStore
    entries: dict[str, SeasonalSchemaAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSchemaAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSchemaAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSchemaAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSchemaAgreement]:
        return self.inner.list()


def new_cached_seasonal_schema_agreement_store(
    inner: MemorySeasonalSchemaAgreementStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSchemaAgreementStore:
    return CachedSeasonalSchemaAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSchemaAgreementQuery:
    """Selects seasonal schema agreements. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSchemaAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSchemaAgreement]) -> list[SeasonalSchemaAgreement]:
        matched: list[SeasonalSchemaAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_schema_agreements(
    store: SeasonalSchemaAgreementStore,
    query: SeasonalSchemaAgreementQuery,
) -> list[SeasonalSchemaAgreement]:
    return query.apply(store.list())


class SeasonalSchemaAgreementModifier(Protocol):
    """One step of the seasonal schema agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalSchemaAgreement, value: float) -> float: ...


@dataclass
class CapSeasonalSchemaAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalSchemaAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleSeasonalSchemaAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalSchemaAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalSchemaAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalSchemaAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalSchemaAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalSchemaAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalSchemaAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalSchemaAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalSchemaAgreementEngine:
    """Runs the seasonal schema agreement steps in order and keeps a trace of each."""

    steps: list[SeasonalSchemaAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalSchemaAgreement) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalSchemaAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_schema_agreement_engine() -> SeasonalSchemaAgreementEngine:
    return SeasonalSchemaAgreementEngine(
        steps=[CapSeasonalSchemaAgreementAdjuster(cap=34239.0), TitleSeasonalSchemaAgreementAdjuster(factors={"central": 0.9}), TieredSeasonalSchemaAgreementAdjuster(bounds=[2555.0, 9966.0], rates=[1.09, 0.99]), PercentSeasonalSchemaAgreementAdjuster(percent=5.7), MinimumSeasonalSchemaAgreementAdjuster(minimum=6.3)],
        trace=[],
        floor=1.0,
        ceiling=12668.7,
    )


@dataclass
class SeasonalSchemaAgreementView:
    """How screens and exports show a seasonal schema agreement."""

    code: str
    title_text: str
    weight: str
    ratio_text: str
    summary_text: str
    reviewer: str
    expires_at: str
    capacity_text: str
    timezone: str
    status_label: str


def to_seasonal_schema_agreement_view(item: SeasonalSchemaAgreement) -> SeasonalSchemaAgreementView:
    return SeasonalSchemaAgreementView(
        code=truncate(item.code, 120),
        title_text=truncate(item.title, 64),
        weight=format(item.weight, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        summary_text=truncate(item.summary, 64),
        reviewer=truncate(item.reviewer, 64),
        expires_at=str(item.expires_at),
        capacity_text=str(item.capacity),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_schema_agreement_views(items: list[SeasonalSchemaAgreement]) -> list[SeasonalSchemaAgreementView]:
    views: list[SeasonalSchemaAgreementView] = []
    for item in items:
        views.append(to_seasonal_schema_agreement_view(item))
    return views


def sum_seasonal_schema_agreement_view(view: SeasonalSchemaAgreementView) -> float:
    parsed_weight = float(view.weight)
    parsed_ratio = float(view.ratio_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_weight + parsed_ratio + float(parsed_expires_at)


@dataclass
class SeasonalSchemaAgreementReport:
    """Totals of seasonal schema agreements by title."""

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


def build_seasonal_schema_agreement_report(
    title: str,
    items: list[SeasonalSchemaAgreement],
    clock: Clock,
) -> SeasonalSchemaAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalSchemaAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalSchemaAgreementWorkflow:
    """Moves seasonal schema agreements through their life cycle and keeps a journal of what it did."""

    store: SeasonalSchemaAgreementStore
    validator: SeasonalSchemaAgreementValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalSchemaAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal schema agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalSchemaAgreementStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal schema agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalSchemaAgreementStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal schema agreement {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_seasonal_schema_agreement_workflow(
    store: SeasonalSchemaAgreementStore,
    clock: Clock,
) -> SeasonalSchemaAgreementWorkflow:
    return SeasonalSchemaAgreementWorkflow(
        store=store,
        validator=default_seasonal_schema_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_schema_agreement_engine(),
    )


def seasonal_schema_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_schema_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-schema-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
