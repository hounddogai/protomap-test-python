"""Seasonal glossary term plans: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.request.legacy_certification_digest import LegacyCertificationDigest
from acme_data.domains.catalogops.certification.request.scheduled_certification_request import (
    normalize_scheduled_certification_request_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalGlossaryTermPlanStatus(StrEnum):
    """Where a seasonal glossary term plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalGlossaryTermPlan:
    """A seasonal glossary term plan. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    batch_size: int
    checksum: str
    visible: bool
    country: str
    ends_at: int
    sequence: int
    sample_rate: float
    status: SeasonalGlossaryTermPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalGlossaryTermPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalGlossaryTermPlanStatus) -> bool:
        match self.status:
            case SeasonalGlossaryTermPlanStatus.IDLE:
                return next_ == SeasonalGlossaryTermPlanStatus.DRAINING
            case SeasonalGlossaryTermPlanStatus.WARMING:
                return next_ == SeasonalGlossaryTermPlanStatus.READY or next_ == SeasonalGlossaryTermPlanStatus.DRAINING
            case SeasonalGlossaryTermPlanStatus.READY:
                match next_:
                    case SeasonalGlossaryTermPlanStatus.DRAINING | SeasonalGlossaryTermPlanStatus.STOPPED:
                        return True
                return False
            case SeasonalGlossaryTermPlanStatus.DRAINING:
                return next_ == SeasonalGlossaryTermPlanStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalGlossaryTermPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal glossary term plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.batch_size) - float(self.ends_at), 2)

    def copy(self) -> SeasonalGlossaryTermPlan:
        return SeasonalGlossaryTermPlan(
            code=self.code,
            label=self.label,
            drift=self.drift,
            batch_size=self.batch_size,
            checksum=self.checksum,
            visible=self.visible,
            country=self.country,
            ends_at=self.ends_at,
            sequence=self.sequence,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_seasonal_glossary_term_plan(code: str, label: str) -> SeasonalGlossaryTermPlan:
    """Starts a seasonal glossary term plan in status idle."""
    return SeasonalGlossaryTermPlan(
        code=code,
        label=label,
        drift=0.0,
        batch_size=0,
        checksum="",
        visible=False,
        country="",
        ends_at=0,
        sequence=0,
        sample_rate=0.0,
        status=SeasonalGlossaryTermPlanStatus.IDLE,
    )


class SeasonalGlossaryTermPlanRule(Protocol):
    """A rule a seasonal glossary term plan must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalGlossaryTermPlan) -> list[str]: ...


@dataclass
class SeasonalGlossaryTermPlanLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalGlossaryTermPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalGlossaryTermPlanEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalGlossaryTermPlan) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalGlossaryTermPlanChecksumLengthRule:
    max_length: int

    def check(self, item: SeasonalGlossaryTermPlan) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalGlossaryTermPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalGlossaryTermPlan) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class SeasonalGlossaryTermPlanCountryLengthRule:
    max_length: int

    def check(self, item: SeasonalGlossaryTermPlan) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalGlossaryTermPlanVisibleGuardRule:
    limit: float

    def check(self, item: SeasonalGlossaryTermPlan) -> list[str]:
        if item.visible and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while visible"]
        return []


@dataclass
class SeasonalGlossaryTermPlanValidator:
    """Runs every rule of a seasonal glossary term plan."""

    rules: list[SeasonalGlossaryTermPlanRule]

    def validate(self, item: SeasonalGlossaryTermPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalGlossaryTermPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalGlossaryTermPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_glossary_term_plan_validator() -> SeasonalGlossaryTermPlanValidator:
    return SeasonalGlossaryTermPlanValidator(
        rules=[SeasonalGlossaryTermPlanLabelLengthRule(max_length=80), SeasonalGlossaryTermPlanEndsAtRangeRule(min=16, max=1000), SeasonalGlossaryTermPlanChecksumLengthRule(max_length=1000), SeasonalGlossaryTermPlanBatchSizeRangeRule(min=64, max=3600), SeasonalGlossaryTermPlanCountryLengthRule(max_length=255), SeasonalGlossaryTermPlanVisibleGuardRule(limit=0.1)],
    )


class SeasonalGlossaryTermPlanStore(Protocol):
    """Keeps seasonal glossary term plans by code."""

    def find(self, code: str) -> SeasonalGlossaryTermPlan | None: ...

    def save(self, item: SeasonalGlossaryTermPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalGlossaryTermPlan]: ...


@dataclass
class MemorySeasonalGlossaryTermPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalGlossaryTermPlan]
    order: list[str]

    def find(self, code: str) -> SeasonalGlossaryTermPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalGlossaryTermPlan) -> None:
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

    def list(self) -> list[SeasonalGlossaryTermPlan]:
        out: list[SeasonalGlossaryTermPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_glossary_term_plan_store() -> SeasonalGlossaryTermPlanStore:
    return MemorySeasonalGlossaryTermPlanStore(items={}, order=[])


@dataclass
class CachedSeasonalGlossaryTermPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalGlossaryTermPlanStore
    entries: dict[str, SeasonalGlossaryTermPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalGlossaryTermPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalGlossaryTermPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalGlossaryTermPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalGlossaryTermPlan]:
        return self.inner.list()


def new_cached_seasonal_glossary_term_plan_store(
    inner: MemorySeasonalGlossaryTermPlanStore,
    ttl: int,
    clock: Clock,
) -> SeasonalGlossaryTermPlanStore:
    return CachedSeasonalGlossaryTermPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalGlossaryTermPlanQuery:
    """Selects seasonal glossary term plans. Empty fields match all."""

    country: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalGlossaryTermPlan) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalGlossaryTermPlan]) -> list[SeasonalGlossaryTermPlan]:
        matched: list[SeasonalGlossaryTermPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_glossary_term_plans(
    store: SeasonalGlossaryTermPlanStore,
    query: SeasonalGlossaryTermPlanQuery,
) -> list[SeasonalGlossaryTermPlan]:
    return query.apply(store.list())


class SeasonalGlossaryTermPlanStep(Protocol):
    """One step of the seasonal glossary term plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalGlossaryTermPlan, value: float) -> float: ...


@dataclass
class TieredSeasonalGlossaryTermPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalGlossaryTermPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalGlossaryTermPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalGlossaryTermPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalGlossaryTermPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalGlossaryTermPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalGlossaryTermPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalGlossaryTermPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalGlossaryTermPlanSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: SeasonalGlossaryTermPlan, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class RoundingSeasonalGlossaryTermPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalGlossaryTermPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalGlossaryTermPlanEngine:
    """Runs the seasonal glossary term plan steps in order and keeps a trace of each."""

    steps: list[SeasonalGlossaryTermPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalGlossaryTermPlan) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[SeasonalGlossaryTermPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_glossary_term_plan_engine(flags: Registry) -> SeasonalGlossaryTermPlanEngine:
    return SeasonalGlossaryTermPlanEngine(
        steps=[TieredSeasonalGlossaryTermPlanAdjuster(bounds=[4517.0, 7723.0, 9588.0], rates=[0.94, 1.14, 1.18]), MinimumSeasonalGlossaryTermPlanAdjuster(minimum=25.6), CapSeasonalGlossaryTermPlanAdjuster(cap=30006.0), FlaggedSeasonalGlossaryTermPlanAdjuster(flags=flags, flag="seasonal-glossary-term-plan-lenient", percent=-8.3), SeasonalGlossaryTermPlanSampleRateOffsetAdjuster(weight=0.34), RoundingSeasonalGlossaryTermPlanAdjuster(step=0.05)],
        trace=[],
        floor=2.1,
        ceiling=91030.5,
    )


@dataclass
class SeasonalGlossaryTermPlanReport:
    """Totals of seasonal glossary term plans by country."""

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


def build_seasonal_glossary_term_plan_report(
    title: str,
    items: list[SeasonalGlossaryTermPlan],
    clock: Clock,
) -> SeasonalGlossaryTermPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalGlossaryTermPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalGlossaryTermPlanWorkflow:
    """Moves seasonal glossary term plans through their life cycle and keeps a journal of what it did."""

    store: SeasonalGlossaryTermPlanStore
    validator: SeasonalGlossaryTermPlanValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalGlossaryTermPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal glossary term plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalGlossaryTermPlanStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal glossary term plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalGlossaryTermPlanStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal glossary term plan {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_glossary_term_plan_workflow(
    store: SeasonalGlossaryTermPlanStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalGlossaryTermPlanWorkflow:
    return SeasonalGlossaryTermPlanWorkflow(
        store=store,
        validator=default_seasonal_glossary_term_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_glossary_term_plan_engine(flags),
    )


def probe_seasonal_glossary_term_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-glossary-term-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_glossary_term_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_legacy_certification_digests_for_plan(items: list[LegacyCertificationDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_seasonal_glossary_term_plans_from_digest(
    items: list[LegacyCertificationDigest],
) -> list[SeasonalGlossaryTermPlan]:
    out: list[SeasonalGlossaryTermPlan] = []
    for item in items:
        derived = new_seasonal_glossary_term_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_seasonal_glossary_term_plan(item: SeasonalGlossaryTermPlan) -> str:
    return normalize_scheduled_certification_request_code(item.code)
