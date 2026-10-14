"""Global dead letter thresholds: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.seasonal_letter_audit.default_dead_letter_audit import (
    classify_default_dead_letter_audit,
)
from acme_data.domains.streaming.dead_letter.seasonal_letter_audit.rolling_dead_letter_proposal import (
    RollingDeadLetterProposal,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlobalDeadLetterThresholdStatus(StrEnum):
    """Where a global dead letter threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalDeadLetterThreshold:
    """A global dead letter threshold. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    category: str
    external_ref: str
    accuracy: float
    country: str
    duration_minutes: int
    version: int
    quantity: int
    status: GlobalDeadLetterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeadLetterThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeadLetterThresholdStatus) -> bool:
        match self.status:
            case GlobalDeadLetterThresholdStatus.CREATED:
                return next_ == GlobalDeadLetterThresholdStatus.VALIDATED or next_ == GlobalDeadLetterThresholdStatus.PUBLISHED
            case GlobalDeadLetterThresholdStatus.VALIDATED:
                return next_ == GlobalDeadLetterThresholdStatus.RETIRED
            case GlobalDeadLetterThresholdStatus.PUBLISHED:
                match next_:
                    case GlobalDeadLetterThresholdStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeadLetterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dead letter threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(self.accuracy * float(self.quantity), 2)

    def copy(self) -> GlobalDeadLetterThreshold:
        return GlobalDeadLetterThreshold(
            code=self.code,
            name=self.name,
            locale=self.locale,
            category=self.category,
            external_ref=self.external_ref,
            accuracy=self.accuracy,
            country=self.country,
            duration_minutes=self.duration_minutes,
            version=self.version,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_dead_letter_threshold(code: str, name: str) -> GlobalDeadLetterThreshold:
    """Starts a global dead letter threshold in status created."""
    return GlobalDeadLetterThreshold(
        code=code,
        name=name,
        locale="",
        category="",
        external_ref="",
        accuracy=0.0,
        country="",
        duration_minutes=0,
        version=0,
        quantity=0,
        status=GlobalDeadLetterThresholdStatus.CREATED,
    )


class GlobalDeadLetterThresholdRule(Protocol):
    """A rule a global dead letter threshold must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeadLetterThreshold) -> list[str]: ...


@dataclass
class GlobalDeadLetterThresholdRequiredCodeRule:
    message: str

    def check(self, item: GlobalDeadLetterThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeadLetterThresholdVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalDeadLetterThreshold) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class GlobalDeadLetterThresholdAllowedCountryRule:
    allowed: list[str]

    def check(self, item: GlobalDeadLetterThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is inconsistent"]
        return []


@dataclass
class GlobalDeadLetterThresholdValidator:
    """Runs every rule of a global dead letter threshold."""

    rules: list[GlobalDeadLetterThresholdRule]

    def validate(self, item: GlobalDeadLetterThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDeadLetterThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeadLetterThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dead_letter_threshold_validator() -> GlobalDeadLetterThresholdValidator:
    return GlobalDeadLetterThresholdValidator(
        rules=[GlobalDeadLetterThresholdRequiredCodeRule(message="global dead letter threshold needs an entry"), GlobalDeadLetterThresholdVersionRangeRule(min=16, max=3600), GlobalDeadLetterThresholdAllowedCountryRule(allowed=["capped"])],
    )


class GlobalDeadLetterThresholdStore(Protocol):
    """Keeps global dead letter thresholds by code."""

    def find(self, code: str) -> GlobalDeadLetterThreshold | None: ...

    def save(self, item: GlobalDeadLetterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDeadLetterThreshold]: ...


@dataclass
class MemoryGlobalDeadLetterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDeadLetterThreshold]
    order: list[str]

    def find(self, code: str) -> GlobalDeadLetterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDeadLetterThreshold) -> None:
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

    def list(self) -> list[GlobalDeadLetterThreshold]:
        out: list[GlobalDeadLetterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_dead_letter_threshold_store() -> GlobalDeadLetterThresholdStore:
    return MemoryGlobalDeadLetterThresholdStore(items={}, order=[])


@dataclass
class CachedGlobalDeadLetterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDeadLetterThresholdStore
    entries: dict[str, GlobalDeadLetterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDeadLetterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDeadLetterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDeadLetterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDeadLetterThreshold]:
        return self.inner.list()


def new_cached_global_dead_letter_threshold_store(
    inner: MemoryGlobalDeadLetterThresholdStore,
    ttl: int,
    clock: Clock,
) -> GlobalDeadLetterThresholdStore:
    return CachedGlobalDeadLetterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDeadLetterThresholdQuery:
    """Selects global dead letter thresholds. Empty fields match all."""

    locale: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDeadLetterThreshold) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDeadLetterThreshold]) -> list[GlobalDeadLetterThreshold]:
        matched: list[GlobalDeadLetterThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_dead_letter_thresholds(
    store: GlobalDeadLetterThresholdStore,
    query: GlobalDeadLetterThresholdQuery,
) -> list[GlobalDeadLetterThreshold]:
    return query.apply(store.list())


class GlobalDeadLetterThresholdFactor(Protocol):
    """One step of the global dead letter threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeadLetterThreshold, value: float) -> float: ...


@dataclass
class LocaleGlobalDeadLetterThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: GlobalDeadLetterThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalDeadLetterThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalDeadLetterThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlobalDeadLetterThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalDeadLetterThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalDeadLetterThresholdAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: GlobalDeadLetterThreshold, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingGlobalDeadLetterThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalDeadLetterThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalDeadLetterThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalDeadLetterThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalDeadLetterThresholdEngine:
    """Runs the global dead letter threshold steps in order and keeps a trace of each."""

    steps: list[GlobalDeadLetterThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalDeadLetterThreshold) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[GlobalDeadLetterThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_dead_letter_threshold_engine() -> GlobalDeadLetterThresholdEngine:
    return GlobalDeadLetterThresholdEngine(
        steps=[LocaleGlobalDeadLetterThresholdAdjuster(factors={"central": 1.28, "south": 0.94}), MinimumGlobalDeadLetterThresholdAdjuster(minimum=21.6), TieredGlobalDeadLetterThresholdAdjuster(bounds=[1120.0, 3806.0, 6764.0], rates=[0.89, 0.9, 1.18]), GlobalDeadLetterThresholdAccuracyOffsetAdjuster(weight=1.73), RoundingGlobalDeadLetterThresholdAdjuster(step=0.1), PercentGlobalDeadLetterThresholdAdjuster(percent=6.4)],
        trace=[],
        floor=2.3,
        ceiling=17948.6,
    )


@dataclass
class GlobalDeadLetterThresholdView:
    """How screens and exports show a global dead letter threshold."""

    code: str
    name_text: str
    locale_text: str
    category_text: str
    external_ref: str
    accuracy: str
    country: str
    duration_minutes: str
    version: str
    quantity: str
    status_label: str


def to_global_dead_letter_threshold_view(item: GlobalDeadLetterThreshold) -> GlobalDeadLetterThresholdView:
    return GlobalDeadLetterThresholdView(
        code=truncate(item.code, 40),
        name_text=truncate(item.name, 64),
        locale_text=item.locale,
        category_text=item.category,
        external_ref=item.external_ref,
        accuracy=format(item.accuracy, ".2f"),
        country=item.country,
        duration_minutes=str(item.duration_minutes),
        version=str(item.version),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_global_dead_letter_threshold_views(
    items: list[GlobalDeadLetterThreshold],
) -> list[GlobalDeadLetterThresholdView]:
    views: list[GlobalDeadLetterThresholdView] = []
    for item in items:
        views.append(to_global_dead_letter_threshold_view(item))
    return views


def sum_global_dead_letter_threshold_view(view: GlobalDeadLetterThresholdView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_version = int(view.version)
    return parsed_accuracy + float(parsed_duration_minutes) + float(parsed_version)


@dataclass
class GlobalDeadLetterThresholdService:
    """Moves global dead letter thresholds through their life cycle and keeps a journal of what it did."""

    store: GlobalDeadLetterThresholdStore
    validator: GlobalDeadLetterThresholdValidator
    clock: Clock
    journal: list[str]
    engine: GlobalDeadLetterThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDeadLetterThresholdStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDeadLetterThresholdStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter threshold {code} not found")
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


def new_global_dead_letter_threshold_service(
    store: GlobalDeadLetterThresholdStore,
    clock: Clock,
) -> GlobalDeadLetterThresholdService:
    return GlobalDeadLetterThresholdService(
        store=store,
        validator=default_global_dead_letter_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_global_dead_letter_threshold_engine(),
    )


def global_dead_letter_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def global_dead_letter_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49603.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49603.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_dead_letter_threshold_code(code: str) -> str:
    """Puts a global dead letter threshold code in its canonical GDLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GDLT-"):
        return clean
    return f"GDLT-{clean.replace(' ', '-')}"


def summarize_rolling_dead_letter_proposals_for_threshold(
    items: list[RollingDeadLetterProposal],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_global_dead_letter_thresholds_from_proposal(
    items: list[RollingDeadLetterProposal],
) -> list[GlobalDeadLetterThreshold]:
    out: list[GlobalDeadLetterThreshold] = []
    for item in items:
        derived = new_global_dead_letter_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_global_dead_letter_threshold(item: GlobalDeadLetterThreshold) -> str:
    return classify_default_dead_letter_audit(item.weighted_value())
