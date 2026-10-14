"""Lenient guardrail rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.schedule.tiered_exposure_quota import (
    TieredExposureQuota,
    normalize_tiered_exposure_quota_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientGuardrailRollupStatus(StrEnum):
    """Where a lenient guardrail rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientGuardrailRollup:
    """A lenient guardrail rollup as the guardrail team keeps it."""

    code: str
    label: str
    budget: float
    revision: int
    category: str
    status: LenientGuardrailRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGuardrailRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientGuardrailRollupStatus) -> bool:
        match self.status:
            case LenientGuardrailRollupStatus.NEW:
                return next_ == LenientGuardrailRollupStatus.RUNNING
            case LenientGuardrailRollupStatus.QUEUED:
                return next_ == LenientGuardrailRollupStatus.FAILED
            case LenientGuardrailRollupStatus.RUNNING:
                match next_:
                    case LenientGuardrailRollupStatus.FAILED:
                        return True
                return False
            case LenientGuardrailRollupStatus.DONE:
                return next_ == LenientGuardrailRollupStatus.FAILED
        return False

    def move_to(self, next_: LenientGuardrailRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient guardrail rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'lenient guardrail rollup'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.revision) * self.budget, 2)

    def copy(self) -> LenientGuardrailRollup:
        return LenientGuardrailRollup(
            code=self.code,
            label=self.label,
            budget=self.budget,
            revision=self.revision,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_guardrail_rollup(code: str, label: str) -> LenientGuardrailRollup:
    """Starts a lenient guardrail rollup in status new."""
    return LenientGuardrailRollup(
        code=code,
        label=label,
        budget=0.0,
        revision=0,
        category="",
        status=LenientGuardrailRollupStatus.NEW,
    )


class LenientGuardrailRollupRule(Protocol):
    """A rule a lenient guardrail rollup must pass. Check returns its problems, or none."""

    def check(self, item: LenientGuardrailRollup) -> list[str]: ...


@dataclass
class LenientGuardrailRollupLabelLengthRule:
    max_length: int

    def check(self, item: LenientGuardrailRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGuardrailRollupCodePrefixRule:
    prefix: str

    def check(self, item: LenientGuardrailRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientGuardrailRollupRevisionRangeRule:
    min: int
    max: int

    def check(self, item: LenientGuardrailRollup) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientGuardrailRollupAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: LenientGuardrailRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is inconsistent"]
        return []


@dataclass
class LenientGuardrailRollupRequiredCategoryRule:
    message: str

    def check(self, item: LenientGuardrailRollup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGuardrailRollupValidator:
    """Runs every rule of a lenient guardrail rollup."""

    rules: list[LenientGuardrailRollupRule]

    def validate(self, item: LenientGuardrailRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGuardrailRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGuardrailRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_guardrail_rollup_validator() -> LenientGuardrailRollupValidator:
    return LenientGuardrailRollupValidator(
        rules=[LenientGuardrailRollupLabelLengthRule(max_length=16), LenientGuardrailRollupCodePrefixRule(prefix="OPS"), LenientGuardrailRollupRevisionRangeRule(min=120, max=255), LenientGuardrailRollupAllowedCategoryRule(allowed=[]), LenientGuardrailRollupRequiredCategoryRule(message="lenient guardrail rollup needs an entry")],
    )


class LenientGuardrailRollupStore(Protocol):
    """Keeps lenient guardrail rollups by code."""

    def find(self, code: str) -> LenientGuardrailRollup | None: ...

    def save(self, item: LenientGuardrailRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGuardrailRollup]: ...


@dataclass
class MemoryLenientGuardrailRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGuardrailRollup]
    order: list[str]

    def find(self, code: str) -> LenientGuardrailRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGuardrailRollup) -> None:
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

    def list(self) -> list[LenientGuardrailRollup]:
        out: list[LenientGuardrailRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_guardrail_rollup_store() -> LenientGuardrailRollupStore:
    return MemoryLenientGuardrailRollupStore(items={}, order=[])


@dataclass
class CachedLenientGuardrailRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGuardrailRollupStore
    entries: dict[str, LenientGuardrailRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGuardrailRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGuardrailRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGuardrailRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGuardrailRollup]:
        return self.inner.list()


def new_cached_lenient_guardrail_rollup_store(
    inner: MemoryLenientGuardrailRollupStore,
    ttl: int,
    clock: Clock,
) -> LenientGuardrailRollupStore:
    return CachedLenientGuardrailRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGuardrailRollupQuery:
    """Selects lenient guardrail rollups. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGuardrailRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGuardrailRollup]) -> list[LenientGuardrailRollup]:
        matched: list[LenientGuardrailRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_guardrail_rollups(
    store: LenientGuardrailRollupStore,
    query: LenientGuardrailRollupQuery,
) -> list[LenientGuardrailRollup]:
    return query.apply(store.list())


class LenientGuardrailRollupAdjuster(Protocol):
    """One step of the lenient guardrail rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGuardrailRollup, value: float) -> float: ...


@dataclass
class PercentLenientGuardrailRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientGuardrailRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientGuardrailRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientGuardrailRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientGuardrailRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientGuardrailRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryLenientGuardrailRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LenientGuardrailRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientGuardrailRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientGuardrailRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientGuardrailRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientGuardrailRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientGuardrailRollupEngine:
    """Runs the lenient guardrail rollup steps in order and keeps a trace of each."""

    steps: list[LenientGuardrailRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientGuardrailRollup) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[LenientGuardrailRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_guardrail_rollup_engine() -> LenientGuardrailRollupEngine:
    return LenientGuardrailRollupEngine(
        steps=[PercentLenientGuardrailRollupAdjuster(percent=22.2), TieredLenientGuardrailRollupAdjuster(bounds=[609.0, 2973.0, 4456.0, 8701.0], rates=[1.0, 1.13, 1.17, 0.85]), MinimumLenientGuardrailRollupAdjuster(minimum=37.3), CategoryLenientGuardrailRollupAdjuster(factors={"retail": 1.39}), RoundingLenientGuardrailRollupAdjuster(step=0.05), CapLenientGuardrailRollupAdjuster(cap=29186.0)],
        trace=[],
        floor=4.7,
        ceiling=96002.4,
    )


@dataclass
class LenientGuardrailRollupView:
    """How screens and exports show a lenient guardrail rollup."""

    code: str
    label: str
    budget_text: str
    revision: str
    category_text: str
    status_label: str


def to_lenient_guardrail_rollup_view(item: LenientGuardrailRollup) -> LenientGuardrailRollupView:
    return LenientGuardrailRollupView(
        code=truncate(item.code, 40),
        label=item.label,
        budget_text=format(item.budget, ".2f"),
        revision=str(item.revision),
        category_text=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_guardrail_rollup_views(items: list[LenientGuardrailRollup]) -> list[LenientGuardrailRollupView]:
    views: list[LenientGuardrailRollupView] = []
    for item in items:
        views.append(to_lenient_guardrail_rollup_view(item))
    return views


def sum_lenient_guardrail_rollup_view(view: LenientGuardrailRollupView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_revision = int(view.revision)
    return parsed_budget + float(parsed_revision)


@dataclass
class LenientGuardrailRollupManager:
    """Moves lenient guardrail rollups through their life cycle and keeps a journal of what it did."""

    store: LenientGuardrailRollupStore
    validator: LenientGuardrailRollupValidator
    clock: Clock
    journal: list[str]
    engine: LenientGuardrailRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGuardrailRollupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGuardrailRollupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_lenient_guardrail_rollup_manager(
    store: LenientGuardrailRollupStore,
    clock: Clock,
) -> LenientGuardrailRollupManager:
    return LenientGuardrailRollupManager(
        store=store,
        validator=default_lenient_guardrail_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_guardrail_rollup_engine(),
    )


def probe_lenient_guardrail_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-guardrail-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_guardrail_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10704.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10704.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_guardrail_rollup(score: float) -> str:
    """Names the band a lenient guardrail rollup score falls in."""
    if score < 32.7:
        return "watch"
    if score < 34.4:
        return "critical"
    if score < 57.2:
        return "low"
    if score < 62.4:
        return "ok"
    return "minimal"


def summarize_tiered_exposure_quotas_for_rollup(items: list[TieredExposureQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_lenient_guardrail_rollups_from_quota(items: list[TieredExposureQuota]) -> list[LenientGuardrailRollup]:
    out: list[LenientGuardrailRollup] = []
    for item in items:
        derived = new_lenient_guardrail_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_lenient_guardrail_rollup(item: LenientGuardrailRollup) -> str:
    return normalize_tiered_exposure_quota_code(item.code)
