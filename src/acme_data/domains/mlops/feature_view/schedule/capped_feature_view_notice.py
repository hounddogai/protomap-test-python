"""Capped feature view notices: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedFeatureViewNoticeStatus(StrEnum):
    """Where a capped feature view notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedFeatureViewNotice:
    """A capped feature view notice. Its code is unique within a tenant."""

    code: str
    name: str
    unit: str
    weight: float
    checksum: str
    cost: float
    budget: float
    description: str
    grace_days: int
    maximum: float
    job_id: str
    status: CappedFeatureViewNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedFeatureViewNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedFeatureViewNoticeStatus) -> bool:
        match self.status:
            case CappedFeatureViewNoticeStatus.IDLE:
                match next_:
                    case CappedFeatureViewNoticeStatus.WARMING:
                        return True
                return False
            case CappedFeatureViewNoticeStatus.WARMING:
                match next_:
                    case CappedFeatureViewNoticeStatus.READY:
                        return True
                return False
            case CappedFeatureViewNoticeStatus.READY:
                return next_ == CappedFeatureViewNoticeStatus.STOPPED
            case CappedFeatureViewNoticeStatus.DRAINING:
                return next_ == CappedFeatureViewNoticeStatus.STOPPED
        return False

    def move_to(self, next_: CappedFeatureViewNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped feature view notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(self.weight - self.budget, 2)

    def copy(self) -> CappedFeatureViewNotice:
        return CappedFeatureViewNotice(
            code=self.code,
            name=self.name,
            unit=self.unit,
            weight=self.weight,
            checksum=self.checksum,
            cost=self.cost,
            budget=self.budget,
            description=self.description,
            grace_days=self.grace_days,
            maximum=self.maximum,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_feature_view_notice(code: str, name: str) -> CappedFeatureViewNotice:
    """Starts a capped feature view notice in status idle."""
    return CappedFeatureViewNotice(
        code=code,
        name=name,
        unit="",
        weight=0.0,
        checksum="",
        cost=0.0,
        budget=0.0,
        description="",
        grace_days=0,
        maximum=0.0,
        job_id="",
        status=CappedFeatureViewNoticeStatus.IDLE,
    )


class CappedFeatureViewNoticeRule(Protocol):
    """A rule a capped feature view notice must pass. Check returns its problems, or none."""

    def check(self, item: CappedFeatureViewNotice) -> list[str]: ...


@dataclass
class CappedFeatureViewNoticeCodePrefixRule:
    prefix: str

    def check(self, item: CappedFeatureViewNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedFeatureViewNoticeGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedFeatureViewNotice) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedFeatureViewNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedFeatureViewNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class CappedFeatureViewNoticeBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CappedFeatureViewNotice) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedFeatureViewNoticeWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedFeatureViewNotice) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedFeatureViewNoticeValidator:
    """Runs every rule of a capped feature view notice."""

    rules: list[CappedFeatureViewNoticeRule]

    def validate(self, item: CappedFeatureViewNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedFeatureViewNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedFeatureViewNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_feature_view_notice_validator() -> CappedFeatureViewNoticeValidator:
    return CappedFeatureViewNoticeValidator(
        rules=[CappedFeatureViewNoticeCodePrefixRule(prefix="ACM"), CappedFeatureViewNoticeGraceDaysRangeRule(min=255, max=3600), CappedFeatureViewNoticeAllowedCodeRule(allowed=["seasonal"]), CappedFeatureViewNoticeBudgetRangeRule(min=2.1, max=4571.7), CappedFeatureViewNoticeWeightRangeRule(min=6.9, max=990.4)],
    )


class CappedFeatureViewNoticeStore(Protocol):
    """Keeps capped feature view notices by code."""

    def find(self, code: str) -> CappedFeatureViewNotice | None: ...

    def save(self, item: CappedFeatureViewNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedFeatureViewNotice]: ...


@dataclass
class MemoryCappedFeatureViewNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedFeatureViewNotice]
    order: list[str]

    def find(self, code: str) -> CappedFeatureViewNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedFeatureViewNotice) -> None:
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

    def list(self) -> list[CappedFeatureViewNotice]:
        out: list[CappedFeatureViewNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_feature_view_notice_store() -> CappedFeatureViewNoticeStore:
    return MemoryCappedFeatureViewNoticeStore(items={}, order=[])


@dataclass
class CachedCappedFeatureViewNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedFeatureViewNoticeStore
    entries: dict[str, CappedFeatureViewNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedFeatureViewNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedFeatureViewNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedFeatureViewNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedFeatureViewNotice]:
        return self.inner.list()


def new_cached_capped_feature_view_notice_store(
    inner: MemoryCappedFeatureViewNoticeStore,
    ttl: int,
    clock: Clock,
) -> CappedFeatureViewNoticeStore:
    return CachedCappedFeatureViewNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedFeatureViewNoticeQuery:
    """Selects capped feature view notices. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedFeatureViewNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedFeatureViewNotice]) -> list[CappedFeatureViewNotice]:
        matched: list[CappedFeatureViewNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_feature_view_notices(
    store: CappedFeatureViewNoticeStore,
    query: CappedFeatureViewNoticeQuery,
) -> list[CappedFeatureViewNotice]:
    return query.apply(store.list())


class CappedFeatureViewNoticeModifier(Protocol):
    """One step of the capped feature view notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedFeatureViewNotice, value: float) -> float: ...


@dataclass
class PercentCappedFeatureViewNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedFeatureViewNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedFeatureViewNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedFeatureViewNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedFeatureViewNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedFeatureViewNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedFeatureViewNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedFeatureViewNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedFeatureViewNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedFeatureViewNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedFeatureViewNoticeEngine:
    """Runs the capped feature view notice steps in order and keeps a trace of each."""

    steps: list[CappedFeatureViewNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedFeatureViewNotice) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[CappedFeatureViewNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_feature_view_notice_engine(flags: Registry) -> CappedFeatureViewNoticeEngine:
    return CappedFeatureViewNoticeEngine(
        steps=[PercentCappedFeatureViewNoticeAdjuster(percent=-16.9), RoundingCappedFeatureViewNoticeAdjuster(step=0.05), FlaggedCappedFeatureViewNoticeAdjuster(flags=flags, flag="capped-feature-view-notice-tiered", percent=0.3), TieredCappedFeatureViewNoticeAdjuster(bounds=[1596.0, 2572.0, 5471.0], rates=[1.03, 0.91, 1.13]), MinimumCappedFeatureViewNoticeAdjuster(minimum=43.6)],
        trace=[],
        floor=1.7,
        ceiling=10173.8,
    )


@dataclass
class CappedFeatureViewNoticeView:
    """How screens and exports show a capped feature view notice."""

    code: str
    name: str
    unit: str
    weight: str
    checksum: str
    cost_text: str
    budget: str
    description_text: str
    grace_days_text: str
    maximum: str
    job_id: str
    status_label: str


def to_capped_feature_view_notice_view(item: CappedFeatureViewNotice) -> CappedFeatureViewNoticeView:
    return CappedFeatureViewNoticeView(
        code=item.code,
        name=item.name,
        unit=truncate(item.unit, 40),
        weight=format(item.weight, ".2f"),
        checksum=item.checksum,
        cost_text=format(item.cost, ".2f"),
        budget=format(item.budget, ".2f"),
        description_text=item.description,
        grace_days_text=str(item.grace_days),
        maximum=format(item.maximum, ".2f"),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_capped_feature_view_notice_views(items: list[CappedFeatureViewNotice]) -> list[CappedFeatureViewNoticeView]:
    views: list[CappedFeatureViewNoticeView] = []
    for item in items:
        views.append(to_capped_feature_view_notice_view(item))
    return views


def sum_capped_feature_view_notice_view(view: CappedFeatureViewNoticeView) -> float:
    parsed_weight = float(view.weight)
    parsed_cost = float(view.cost_text)
    parsed_budget = float(view.budget)
    return parsed_weight + parsed_cost + parsed_budget


@dataclass
class CappedFeatureViewNoticeCoordinator:
    """Moves capped feature view notices through their life cycle and keeps a journal of what it did."""

    store: CappedFeatureViewNoticeStore
    validator: CappedFeatureViewNoticeValidator
    clock: Clock
    journal: list[str]
    engine: CappedFeatureViewNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped feature view notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedFeatureViewNoticeStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped feature view notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedFeatureViewNoticeStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped feature view notice {code} not found")
        result = self.engine.run(item)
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


def new_capped_feature_view_notice_coordinator(
    store: CappedFeatureViewNoticeStore,
    clock: Clock,
    flags: Registry,
) -> CappedFeatureViewNoticeCoordinator:
    return CappedFeatureViewNoticeCoordinator(
        store=store,
        validator=default_capped_feature_view_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_feature_view_notice_engine(flags),
    )


def capped_feature_view_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_capped_feature_view_notice_code(code: str) -> str:
    """Puts a capped feature view notice code in its canonical CFVN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CFVN-"):
        return clean
    return f"CFVN-{clean.replace(' ', '-')}"


def capped_feature_view_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51801.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51801.0:
            break
        spent += amount
        accepted += 1
    return accepted
