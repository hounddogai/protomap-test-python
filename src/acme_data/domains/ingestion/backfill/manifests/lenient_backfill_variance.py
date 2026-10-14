"""Lenient backfill variances: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.policy.throttle_ledger import ThrottleLedger, classify_throttle_ledger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientBackfillVarianceStatus(StrEnum):
    """Where a lenient backfill variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientBackfillVariance:
    """A lenient backfill variance as the backfill team keeps it."""

    code: str
    name: str
    source: str
    ratio: float
    priority: int
    retries: int
    reviewer: str
    summary: str
    minimum: float
    budget: float
    status: LenientBackfillVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientBackfillVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientBackfillVarianceStatus) -> bool:
        match self.status:
            case LenientBackfillVarianceStatus.REQUESTED:
                return next_ == LenientBackfillVarianceStatus.GRANTED
            case LenientBackfillVarianceStatus.GRANTED:
                match next_:
                    case LenientBackfillVarianceStatus.REVOKED | LenientBackfillVarianceStatus.EXPIRED:
                        return True
                return False
            case LenientBackfillVarianceStatus.REVOKED:
                match next_:
                    case LenientBackfillVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientBackfillVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient backfill variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient backfill variance'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.priority) * float(self.retries), 2)

    def copy(self) -> LenientBackfillVariance:
        return LenientBackfillVariance(
            code=self.code,
            name=self.name,
            source=self.source,
            ratio=self.ratio,
            priority=self.priority,
            retries=self.retries,
            reviewer=self.reviewer,
            summary=self.summary,
            minimum=self.minimum,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_backfill_variance(code: str, name: str) -> LenientBackfillVariance:
    """Starts a lenient backfill variance in status requested."""
    return LenientBackfillVariance(
        code=code,
        name=name,
        source="",
        ratio=0.0,
        priority=0,
        retries=0,
        reviewer="",
        summary="",
        minimum=0.0,
        budget=0.0,
        status=LenientBackfillVarianceStatus.REQUESTED,
    )


class LenientBackfillVarianceRule(Protocol):
    """A rule a lenient backfill variance must pass. Check returns its problems, or none."""

    def check(self, item: LenientBackfillVariance) -> list[str]: ...


@dataclass
class LenientBackfillVariancePriorityRangeRule:
    min: int
    max: int

    def check(self, item: LenientBackfillVariance) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class LenientBackfillVarianceCodeLengthRule:
    max_length: int

    def check(self, item: LenientBackfillVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBackfillVarianceReviewerLengthRule:
    max_length: int

    def check(self, item: LenientBackfillVariance) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBackfillVarianceCodePrefixRule:
    prefix: str

    def check(self, item: LenientBackfillVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientBackfillVarianceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LenientBackfillVariance) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class LenientBackfillVarianceRequiredCodeRule:
    message: str

    def check(self, item: LenientBackfillVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBackfillVarianceValidator:
    """Runs every rule of a lenient backfill variance."""

    rules: list[LenientBackfillVarianceRule]

    def validate(self, item: LenientBackfillVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientBackfillVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientBackfillVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_backfill_variance_validator() -> LenientBackfillVarianceValidator:
    return LenientBackfillVarianceValidator(
        rules=[LenientBackfillVariancePriorityRangeRule(min=255, max=1000), LenientBackfillVarianceCodeLengthRule(max_length=255), LenientBackfillVarianceReviewerLengthRule(max_length=3600), LenientBackfillVarianceCodePrefixRule(prefix="X"), LenientBackfillVarianceMinimumRangeRule(min=6.4, max=3280.0), LenientBackfillVarianceRequiredCodeRule(message="lenient backfill variance needs an entry")],
    )


class LenientBackfillVarianceStore(Protocol):
    """Keeps lenient backfill variances by code."""

    def find(self, code: str) -> LenientBackfillVariance | None: ...

    def save(self, item: LenientBackfillVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientBackfillVariance]: ...


@dataclass
class MemoryLenientBackfillVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientBackfillVariance]
    order: list[str]

    def find(self, code: str) -> LenientBackfillVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientBackfillVariance) -> None:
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

    def list(self) -> list[LenientBackfillVariance]:
        out: list[LenientBackfillVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_backfill_variance_store() -> LenientBackfillVarianceStore:
    return MemoryLenientBackfillVarianceStore(items={}, order=[])


@dataclass
class CachedLenientBackfillVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientBackfillVarianceStore
    entries: dict[str, LenientBackfillVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientBackfillVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientBackfillVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientBackfillVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientBackfillVariance]:
        return self.inner.list()


def new_cached_lenient_backfill_variance_store(
    inner: MemoryLenientBackfillVarianceStore,
    ttl: int,
    clock: Clock,
) -> LenientBackfillVarianceStore:
    return CachedLenientBackfillVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientBackfillVarianceQuery:
    """Selects lenient backfill variances. Empty fields match all."""

    source: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientBackfillVariance) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientBackfillVariance]) -> list[LenientBackfillVariance]:
        matched: list[LenientBackfillVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_backfill_variances(
    store: LenientBackfillVarianceStore,
    query: LenientBackfillVarianceQuery,
) -> list[LenientBackfillVariance]:
    return query.apply(store.list())


class LenientBackfillVarianceModifier(Protocol):
    """One step of the lenient backfill variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientBackfillVariance, value: float) -> float: ...


@dataclass
class TieredLenientBackfillVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientBackfillVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientBackfillVariancePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: LenientBackfillVariance, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumLenientBackfillVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientBackfillVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientBackfillVarianceEngine:
    """Runs the lenient backfill variance steps in order and keeps a trace of each."""

    steps: list[LenientBackfillVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientBackfillVariance) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientBackfillVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_backfill_variance_engine() -> LenientBackfillVarianceEngine:
    return LenientBackfillVarianceEngine(
        steps=[TieredLenientBackfillVarianceAdjuster(bounds=[3470.0, 6997.0], rates=[0.88, 0.94]), LenientBackfillVariancePriorityOffsetAdjuster(weight=0.18), MinimumLenientBackfillVarianceAdjuster(minimum=31.6)],
        trace=[],
        floor=4.2,
        ceiling=8319.0,
    )


@dataclass
class LenientBackfillVarianceView:
    """How screens and exports show a lenient backfill variance."""

    code: str
    name: str
    source_text: str
    ratio: str
    priority: str
    retries: str
    reviewer_text: str
    summary: str
    minimum: str
    budget_text: str
    status_label: str


def to_lenient_backfill_variance_view(item: LenientBackfillVariance) -> LenientBackfillVarianceView:
    return LenientBackfillVarianceView(
        code=truncate(item.code, 40),
        name=item.name,
        source_text=item.source,
        ratio=format(item.ratio, ".2f"),
        priority=str(item.priority),
        retries=str(item.retries),
        reviewer_text=item.reviewer,
        summary=item.summary,
        minimum=format(item.minimum, ".2f"),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_backfill_variance_views(items: list[LenientBackfillVariance]) -> list[LenientBackfillVarianceView]:
    views: list[LenientBackfillVarianceView] = []
    for item in items:
        views.append(to_lenient_backfill_variance_view(item))
    return views


def sum_lenient_backfill_variance_view(view: LenientBackfillVarianceView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_priority = int(view.priority)
    parsed_retries = int(view.retries)
    return parsed_ratio + float(parsed_priority) + float(parsed_retries)


@dataclass
class LenientBackfillVarianceCoordinator:
    """Moves lenient backfill variances through their life cycle and keeps a journal of what it did."""

    store: LenientBackfillVarianceStore
    validator: LenientBackfillVarianceValidator
    clock: Clock
    journal: list[str]
    engine: LenientBackfillVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient backfill variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientBackfillVarianceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient backfill variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientBackfillVarianceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient backfill variance {code} not found")
        result = self.engine.evaluate(item)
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


def new_lenient_backfill_variance_coordinator(
    store: LenientBackfillVarianceStore,
    clock: Clock,
) -> LenientBackfillVarianceCoordinator:
    return LenientBackfillVarianceCoordinator(
        store=store,
        validator=default_lenient_backfill_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_backfill_variance_engine(),
    )


def normalize_lenient_backfill_variance_code(code: str) -> str:
    """Puts a lenient backfill variance code in its canonical LBV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LBV-"):
        return clean
    return f"LBV-{clean.replace(' ', '-')}"


def lenient_backfill_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_lenient_backfill_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-backfill-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_backfill_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_throttle_ledgers_for_variance(items: list[ThrottleLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_lenient_backfill_variances_from_ledger(items: list[ThrottleLedger]) -> list[LenientBackfillVariance]:
    out: list[LenientBackfillVariance] = []
    for item in items:
        derived = new_lenient_backfill_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_lenient_backfill_variance(item: LenientBackfillVariance) -> str:
    return classify_throttle_ledger(item.net_value())
