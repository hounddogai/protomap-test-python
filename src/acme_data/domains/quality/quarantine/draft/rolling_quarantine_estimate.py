"""Rolling quarantine estimates: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.segment.fallback_quarantine_estimate import (
    FallbackQuarantineEstimate,
    fallback_quarantine_estimate_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RollingQuarantineEstimateStatus(StrEnum):
    """Where a rolling quarantine estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingQuarantineEstimate:
    """The record of a rolling quarantine estimate and its current status."""

    code: str
    label: str
    channel: str
    locale: str
    source: str
    quantity: int
    retries: int
    floor_value: float
    drift: float
    model_id: str
    status: RollingQuarantineEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQuarantineEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingQuarantineEstimateStatus) -> bool:
        match self.status:
            case RollingQuarantineEstimateStatus.CREATED:
                match next_:
                    case RollingQuarantineEstimateStatus.RETIRED:
                        return True
                return False
            case RollingQuarantineEstimateStatus.VALIDATED:
                return next_ == RollingQuarantineEstimateStatus.PUBLISHED or next_ == RollingQuarantineEstimateStatus.RETIRED
            case RollingQuarantineEstimateStatus.PUBLISHED:
                return next_ == RollingQuarantineEstimateStatus.RETIRED
        return False

    def move_to(self, next_: RollingQuarantineEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling quarantine estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.quantity) * float(self.retries), 2)

    def copy(self) -> RollingQuarantineEstimate:
        return RollingQuarantineEstimate(
            code=self.code,
            label=self.label,
            channel=self.channel,
            locale=self.locale,
            source=self.source,
            quantity=self.quantity,
            retries=self.retries,
            floor_value=self.floor_value,
            drift=self.drift,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_quarantine_estimate(code: str, label: str) -> RollingQuarantineEstimate:
    """Starts a rolling quarantine estimate in status created."""
    return RollingQuarantineEstimate(
        code=code,
        label=label,
        channel="",
        locale="",
        source="",
        quantity=0,
        retries=0,
        floor_value=0.0,
        drift=0.0,
        model_id="",
        status=RollingQuarantineEstimateStatus.CREATED,
    )


class RollingQuarantineEstimateRule(Protocol):
    """A rule a rolling quarantine estimate must pass. Check returns its problems, or none."""

    def check(self, item: RollingQuarantineEstimate) -> list[str]: ...


@dataclass
class RollingQuarantineEstimateQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RollingQuarantineEstimate) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RollingQuarantineEstimateLabelLengthRule:
    max_length: int

    def check(self, item: RollingQuarantineEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQuarantineEstimateRequiredChannelRule:
    message: str

    def check(self, item: RollingQuarantineEstimate) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQuarantineEstimateRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RollingQuarantineEstimate) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class RollingQuarantineEstimateLocaleLengthRule:
    max_length: int

    def check(self, item: RollingQuarantineEstimate) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQuarantineEstimateCodePrefixRule:
    prefix: str

    def check(self, item: RollingQuarantineEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingQuarantineEstimateValidator:
    """Runs every rule of a rolling quarantine estimate."""

    rules: list[RollingQuarantineEstimateRule]

    def validate(self, item: RollingQuarantineEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingQuarantineEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingQuarantineEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_quarantine_estimate_validator() -> RollingQuarantineEstimateValidator:
    return RollingQuarantineEstimateValidator(
        rules=[RollingQuarantineEstimateQuantityRangeRule(min=80, max=255), RollingQuarantineEstimateLabelLengthRule(max_length=1000), RollingQuarantineEstimateRequiredChannelRule(message="rolling quarantine estimate needs this field"), RollingQuarantineEstimateRetriesRangeRule(min=80, max=86400), RollingQuarantineEstimateLocaleLengthRule(max_length=32), RollingQuarantineEstimateCodePrefixRule(prefix="ACM")],
    )


class RollingQuarantineEstimateStore(Protocol):
    """Keeps rolling quarantine estimates by code."""

    def find(self, code: str) -> RollingQuarantineEstimate | None: ...

    def save(self, item: RollingQuarantineEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingQuarantineEstimate]: ...


@dataclass
class MemoryRollingQuarantineEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingQuarantineEstimate]
    order: list[str]

    def find(self, code: str) -> RollingQuarantineEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingQuarantineEstimate) -> None:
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

    def list(self) -> list[RollingQuarantineEstimate]:
        out: list[RollingQuarantineEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_quarantine_estimate_store() -> RollingQuarantineEstimateStore:
    return MemoryRollingQuarantineEstimateStore(items={}, order=[])


@dataclass
class CachedRollingQuarantineEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingQuarantineEstimateStore
    entries: dict[str, RollingQuarantineEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingQuarantineEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingQuarantineEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingQuarantineEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingQuarantineEstimate]:
        return self.inner.list()


def new_cached_rolling_quarantine_estimate_store(
    inner: MemoryRollingQuarantineEstimateStore,
    ttl: int,
    clock: Clock,
) -> RollingQuarantineEstimateStore:
    return CachedRollingQuarantineEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingQuarantineEstimateQuery:
    """Selects rolling quarantine estimates. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingQuarantineEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingQuarantineEstimate]) -> list[RollingQuarantineEstimate]:
        matched: list[RollingQuarantineEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_quarantine_estimates(
    store: RollingQuarantineEstimateStore,
    query: RollingQuarantineEstimateQuery,
) -> list[RollingQuarantineEstimate]:
    return query.apply(store.list())


class RollingQuarantineEstimateModifier(Protocol):
    """One step of the rolling quarantine estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingQuarantineEstimate, value: float) -> float: ...


@dataclass
class ChannelRollingQuarantineEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RollingQuarantineEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRollingQuarantineEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingQuarantineEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollingQuarantineEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingQuarantineEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingQuarantineEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingQuarantineEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingQuarantineEstimateEngine:
    """Runs the rolling quarantine estimate steps in order and keeps a trace of each."""

    steps: list[RollingQuarantineEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingQuarantineEstimate) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingQuarantineEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_quarantine_estimate_engine() -> RollingQuarantineEstimateEngine:
    return RollingQuarantineEstimateEngine(
        steps=[ChannelRollingQuarantineEstimateAdjuster(factors={"retail": 0.92, "east": 0.74}), RoundingRollingQuarantineEstimateAdjuster(step=1.0), TieredRollingQuarantineEstimateAdjuster(bounds=[1316.0, 1984.0, 3347.0, 8084.0], rates=[1.19, 0.82, 0.88, 0.85]), PercentRollingQuarantineEstimateAdjuster(percent=13.1)],
        trace=[],
        floor=4.1,
        ceiling=58470.8,
    )


@dataclass
class RollingQuarantineEstimateView:
    """How screens and exports show a rolling quarantine estimate."""

    code_text: str
    label: str
    channel: str
    locale_text: str
    source_text: str
    quantity: str
    retries: str
    floor_value: str
    drift_text: str
    model_id: str
    status_label: str


def to_rolling_quarantine_estimate_view(item: RollingQuarantineEstimate) -> RollingQuarantineEstimateView:
    return RollingQuarantineEstimateView(
        code_text=truncate(item.code, 80),
        label=item.label,
        channel=truncate(item.channel, 64),
        locale_text=item.locale,
        source_text=item.source,
        quantity=str(item.quantity),
        retries=str(item.retries),
        floor_value=format(item.floor_value, ".2f"),
        drift_text=format(item.drift, ".2f"),
        model_id=truncate(item.model_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_quarantine_estimate_views(
    items: list[RollingQuarantineEstimate],
) -> list[RollingQuarantineEstimateView]:
    views: list[RollingQuarantineEstimateView] = []
    for item in items:
        views.append(to_rolling_quarantine_estimate_view(item))
    return views


def sum_rolling_quarantine_estimate_view(view: RollingQuarantineEstimateView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_retries = int(view.retries)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_quantity) + float(parsed_retries) + parsed_floor_value


@dataclass
class RollingQuarantineEstimateWorkflow:
    """Moves rolling quarantine estimates through their life cycle and keeps a journal of what it did."""

    store: RollingQuarantineEstimateStore
    validator: RollingQuarantineEstimateValidator
    clock: Clock
    journal: list[str]
    engine: RollingQuarantineEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling quarantine estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingQuarantineEstimateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling quarantine estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingQuarantineEstimateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling quarantine estimate {code} not found")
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


def new_rolling_quarantine_estimate_workflow(
    store: RollingQuarantineEstimateStore,
    clock: Clock,
) -> RollingQuarantineEstimateWorkflow:
    return RollingQuarantineEstimateWorkflow(
        store=store,
        validator=default_rolling_quarantine_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_quarantine_estimate_engine(),
    )


def merge_rolling_quarantine_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_quarantine_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_quarantine_estimates_for_estimate(
    items: list[FallbackQuarantineEstimate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rolling_quarantine_estimates_from_estimate(
    items: list[FallbackQuarantineEstimate],
) -> list[RollingQuarantineEstimate]:
    out: list[RollingQuarantineEstimate] = []
    for item in items:
        derived = new_rolling_quarantine_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_rolling_quarantine_estimate(item: RollingQuarantineEstimate) -> float:
    return fallback_quarantine_estimate_weight(1, True)
