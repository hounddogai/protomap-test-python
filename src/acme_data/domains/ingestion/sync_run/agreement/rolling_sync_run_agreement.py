"""Rolling sync run agreements: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.estimate.fallback_mapping_tier import (
    FallbackMappingTier,
    fallback_mapping_tier_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingSyncRunAgreementStatus(StrEnum):
    """Where a rolling sync run agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingSyncRunAgreement:
    """The record of a rolling sync run agreement and its current status."""

    code: str
    name: str
    watermark: int
    starts_at: int
    amount: float
    locale: str
    created_at: int
    revision: int
    drift: float
    visible: bool
    score: float
    status: RollingSyncRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSyncRunAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingSyncRunAgreementStatus) -> bool:
        match self.status:
            case RollingSyncRunAgreementStatus.OPEN:
                return next_ == RollingSyncRunAgreementStatus.ARCHIVED
            case RollingSyncRunAgreementStatus.IN_REVIEW:
                match next_:
                    case RollingSyncRunAgreementStatus.RESOLVED | RollingSyncRunAgreementStatus.REOPENED:
                        return True
                return False
            case RollingSyncRunAgreementStatus.RESOLVED:
                return next_ == RollingSyncRunAgreementStatus.REOPENED or next_ == RollingSyncRunAgreementStatus.ARCHIVED
            case RollingSyncRunAgreementStatus.REOPENED:
                return next_ == RollingSyncRunAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingSyncRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling sync run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(float(self.revision) - float(self.starts_at), 2)

    def copy(self) -> RollingSyncRunAgreement:
        return RollingSyncRunAgreement(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            starts_at=self.starts_at,
            amount=self.amount,
            locale=self.locale,
            created_at=self.created_at,
            revision=self.revision,
            drift=self.drift,
            visible=self.visible,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_sync_run_agreement(code: str, name: str) -> RollingSyncRunAgreement:
    """Starts a rolling sync run agreement in status open."""
    return RollingSyncRunAgreement(
        code=code,
        name=name,
        watermark=0,
        starts_at=0,
        amount=0.0,
        locale="",
        created_at=0,
        revision=0,
        drift=0.0,
        visible=False,
        score=0.0,
        status=RollingSyncRunAgreementStatus.OPEN,
    )


class RollingSyncRunAgreementRule(Protocol):
    """A rule a rolling sync run agreement must pass. Check returns its problems, or none."""

    def check(self, item: RollingSyncRunAgreement) -> list[str]: ...


@dataclass
class RollingSyncRunAgreementRequiredLocaleRule:
    message: str

    def check(self, item: RollingSyncRunAgreement) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunAgreementStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingSyncRunAgreement) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RollingSyncRunAgreementLocaleLengthRule:
    max_length: int

    def check(self, item: RollingSyncRunAgreement) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSyncRunAgreementAmountRangeRule:
    min: float
    max: float

    def check(self, item: RollingSyncRunAgreement) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSyncRunAgreementRequiredCodeRule:
    message: str

    def check(self, item: RollingSyncRunAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunAgreementCodePrefixRule:
    prefix: str

    def check(self, item: RollingSyncRunAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingSyncRunAgreementValidator:
    """Runs every rule of a rolling sync run agreement."""

    rules: list[RollingSyncRunAgreementRule]

    def validate(self, item: RollingSyncRunAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingSyncRunAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSyncRunAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_sync_run_agreement_validator() -> RollingSyncRunAgreementValidator:
    return RollingSyncRunAgreementValidator(
        rules=[RollingSyncRunAgreementRequiredLocaleRule(message="rolling sync run agreement needs a value"), RollingSyncRunAgreementStartsAtRangeRule(min=64, max=120), RollingSyncRunAgreementLocaleLengthRule(max_length=120), RollingSyncRunAgreementAmountRangeRule(min=7.1, max=3441.4), RollingSyncRunAgreementRequiredCodeRule(message="rolling sync run agreement needs this field"), RollingSyncRunAgreementCodePrefixRule(prefix="X")],
    )


class RollingSyncRunAgreementStore(Protocol):
    """Keeps rolling sync run agreements by code."""

    def find(self, code: str) -> RollingSyncRunAgreement | None: ...

    def save(self, item: RollingSyncRunAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSyncRunAgreement]: ...


@dataclass
class MemoryRollingSyncRunAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSyncRunAgreement]
    order: list[str]

    def find(self, code: str) -> RollingSyncRunAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSyncRunAgreement) -> None:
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

    def list(self) -> list[RollingSyncRunAgreement]:
        out: list[RollingSyncRunAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_sync_run_agreement_store() -> RollingSyncRunAgreementStore:
    return MemoryRollingSyncRunAgreementStore(items={}, order=[])


@dataclass
class CachedRollingSyncRunAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSyncRunAgreementStore
    entries: dict[str, RollingSyncRunAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSyncRunAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSyncRunAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSyncRunAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSyncRunAgreement]:
        return self.inner.list()


def new_cached_rolling_sync_run_agreement_store(
    inner: MemoryRollingSyncRunAgreementStore,
    ttl: int,
    clock: Clock,
) -> RollingSyncRunAgreementStore:
    return CachedRollingSyncRunAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSyncRunAgreementQuery:
    """Selects rolling sync run agreements. Empty fields match all."""

    locale: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSyncRunAgreement) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSyncRunAgreement]) -> list[RollingSyncRunAgreement]:
        matched: list[RollingSyncRunAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_sync_run_agreements(
    store: RollingSyncRunAgreementStore,
    query: RollingSyncRunAgreementQuery,
) -> list[RollingSyncRunAgreement]:
    return query.apply(store.list())


class RollingSyncRunAgreementStep(Protocol):
    """One step of the rolling sync run agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSyncRunAgreement, value: float) -> float: ...


@dataclass
class MinimumRollingSyncRunAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingSyncRunAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollingSyncRunAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingSyncRunAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleRollingSyncRunAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RollingSyncRunAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingSyncRunAgreementEngine:
    """Runs the rolling sync run agreement steps in order and keeps a trace of each."""

    steps: list[RollingSyncRunAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingSyncRunAgreement) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingSyncRunAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_sync_run_agreement_engine() -> RollingSyncRunAgreementEngine:
    return RollingSyncRunAgreementEngine(
        steps=[MinimumRollingSyncRunAgreementAdjuster(minimum=48.4), TieredRollingSyncRunAgreementAdjuster(bounds=[1461.0, 4372.0, 5816.0, 6269.0], rates=[0.81, 0.92, 0.84, 1.11]), LocaleRollingSyncRunAgreementAdjuster(factors={"east": 1.04, "south": 1.01, "west": 1.02})],
        trace=[],
        floor=1.7,
        ceiling=99735.9,
    )


@dataclass
class RollingSyncRunAgreementView:
    """How screens and exports show a rolling sync run agreement."""

    code_text: str
    name_text: str
    watermark: str
    starts_at_text: str
    amount: str
    locale: str
    created_at: str
    revision: str
    drift: str
    visible: str
    score_text: str
    status_label: str


def to_rolling_sync_run_agreement_view(item: RollingSyncRunAgreement) -> RollingSyncRunAgreementView:
    return RollingSyncRunAgreementView(
        code_text=item.code,
        name_text=item.name,
        watermark=str(item.watermark),
        starts_at_text=str(item.starts_at),
        amount=format(item.amount, ".2f"),
        locale=item.locale,
        created_at=str(item.created_at),
        revision=str(item.revision),
        drift=format(item.drift, ".2f"),
        visible=f"{item.visible}",
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_sync_run_agreement_views(items: list[RollingSyncRunAgreement]) -> list[RollingSyncRunAgreementView]:
    views: list[RollingSyncRunAgreementView] = []
    for item in items:
        views.append(to_rolling_sync_run_agreement_view(item))
    return views


def sum_rolling_sync_run_agreement_view(view: RollingSyncRunAgreementView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_starts_at = int(view.starts_at_text)
    parsed_amount = float(view.amount)
    return float(parsed_watermark) + float(parsed_starts_at) + parsed_amount


@dataclass
class RollingSyncRunAgreementReport:
    """Totals of rolling sync run agreements by locale."""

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


def build_rolling_sync_run_agreement_report(
    title: str,
    items: list[RollingSyncRunAgreement],
    clock: Clock,
) -> RollingSyncRunAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return RollingSyncRunAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingSyncRunAgreementWorkflow:
    """Moves rolling sync run agreements through their life cycle and keeps a journal of what it did."""

    store: RollingSyncRunAgreementStore
    validator: RollingSyncRunAgreementValidator
    clock: Clock
    journal: list[str]
    engine: RollingSyncRunAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingSyncRunAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingSyncRunAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling sync run agreement {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_sync_run_agreement_workflow(
    store: RollingSyncRunAgreementStore,
    clock: Clock,
) -> RollingSyncRunAgreementWorkflow:
    return RollingSyncRunAgreementWorkflow(
        store=store,
        validator=default_rolling_sync_run_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_sync_run_agreement_engine(),
    )


def normalize_rolling_sync_run_agreement_code(code: str) -> str:
    """Puts a rolling sync run agreement code in its canonical RSRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRA-"):
        return clean
    return f"RSRA-{clean.replace(' ', '-')}"


def rolling_sync_run_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def rolling_sync_run_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56550.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56550.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_sync_run_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_mapping_tiers_for_agreement(items: list[FallbackMappingTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_rolling_sync_run_agreements_from_tier(items: list[FallbackMappingTier]) -> list[RollingSyncRunAgreement]:
    out: list[RollingSyncRunAgreement] = []
    for item in items:
        derived = new_rolling_sync_run_agreement(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_rolling_sync_run_agreement(item: RollingSyncRunAgreement) -> str:
    return fallback_mapping_tier_bucket(item.effective_load())
