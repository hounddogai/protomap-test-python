"""Default classification targets: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DefaultClassificationTargetStatus(StrEnum):
    """Where a default classification target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultClassificationTarget:
    """The record of a default classification target and its current status."""

    code: str
    label: str
    minimum: float
    visible: bool
    freshness_hours: int
    status: DefaultClassificationTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationTargetStatus) -> bool:
        match self.status:
            case DefaultClassificationTargetStatus.CREATED:
                return next_ == DefaultClassificationTargetStatus.VALIDATED or next_ == DefaultClassificationTargetStatus.PUBLISHED
            case DefaultClassificationTargetStatus.VALIDATED:
                match next_:
                    case DefaultClassificationTargetStatus.PUBLISHED | DefaultClassificationTargetStatus.RETIRED:
                        return True
                return False
            case DefaultClassificationTargetStatus.PUBLISHED:
                return next_ == DefaultClassificationTargetStatus.RETIRED
        return False

    def move_to(self, next_: DefaultClassificationTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(self.minimum + float(self.freshness_hours), 2)

    def copy(self) -> DefaultClassificationTarget:
        return DefaultClassificationTarget(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_classification_target(code: str, label: str) -> DefaultClassificationTarget:
    """Starts a default classification target in status created."""
    return DefaultClassificationTarget(
        code=code,
        label=label,
        minimum=0.0,
        visible=False,
        freshness_hours=0,
        status=DefaultClassificationTargetStatus.CREATED,
    )


class DefaultClassificationTargetRule(Protocol):
    """A rule a default classification target must pass. Check returns its problems, or none."""

    def check(self, item: DefaultClassificationTarget) -> list[str]: ...


@dataclass
class DefaultClassificationTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultClassificationTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class DefaultClassificationTargetMinimumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultClassificationTarget) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class DefaultClassificationTargetCodePrefixRule:
    prefix: str

    def check(self, item: DefaultClassificationTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultClassificationTargetLabelLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationTargetFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DefaultClassificationTarget) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class DefaultClassificationTargetRequiredLabelRule:
    message: str

    def check(self, item: DefaultClassificationTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationTargetValidator:
    """Runs every rule of a default classification target."""

    rules: list[DefaultClassificationTargetRule]

    def validate(self, item: DefaultClassificationTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultClassificationTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultClassificationTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_classification_target_validator() -> DefaultClassificationTargetValidator:
    return DefaultClassificationTargetValidator(
        rules=[DefaultClassificationTargetAllowedCodeRule(allowed=["legacy"]), DefaultClassificationTargetMinimumRangeRule(min=1.1, max=2807.2), DefaultClassificationTargetCodePrefixRule(prefix="OPS"), DefaultClassificationTargetLabelLengthRule(max_length=16), DefaultClassificationTargetFreshnessHoursRangeRule(min=80, max=3600), DefaultClassificationTargetRequiredLabelRule(message="default classification target needs this field")],
    )


class DefaultClassificationTargetStore(Protocol):
    """Keeps default classification targets by code."""

    def find(self, code: str) -> DefaultClassificationTarget | None: ...

    def save(self, item: DefaultClassificationTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultClassificationTarget]: ...


@dataclass
class MemoryDefaultClassificationTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultClassificationTarget]
    order: list[str]

    def find(self, code: str) -> DefaultClassificationTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultClassificationTarget) -> None:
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

    def list(self) -> list[DefaultClassificationTarget]:
        out: list[DefaultClassificationTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_classification_target_store() -> DefaultClassificationTargetStore:
    return MemoryDefaultClassificationTargetStore(items={}, order=[])


@dataclass
class CachedDefaultClassificationTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultClassificationTargetStore
    entries: dict[str, DefaultClassificationTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultClassificationTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultClassificationTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultClassificationTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultClassificationTarget]:
        return self.inner.list()


def new_cached_default_classification_target_store(
    inner: MemoryDefaultClassificationTargetStore,
    ttl: int,
    clock: Clock,
) -> DefaultClassificationTargetStore:
    return CachedDefaultClassificationTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultClassificationTargetQuery:
    """Selects default classification targets. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultClassificationTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultClassificationTarget]) -> list[DefaultClassificationTarget]:
        matched: list[DefaultClassificationTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_classification_targets(
    store: DefaultClassificationTargetStore,
    query: DefaultClassificationTargetQuery,
) -> list[DefaultClassificationTarget]:
    return query.apply(store.list())


class DefaultClassificationTargetModifier(Protocol):
    """One step of the default classification target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultClassificationTarget, value: float) -> float: ...


@dataclass
class RoundingDefaultClassificationTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultClassificationTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultClassificationTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultClassificationTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultClassificationTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultClassificationTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelDefaultClassificationTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultClassificationTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultClassificationTargetEngine:
    """Runs the default classification target steps in order and keeps a trace of each."""

    steps: list[DefaultClassificationTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultClassificationTarget) -> float:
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

    def evaluate_all(self, items: list[DefaultClassificationTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_classification_target_engine() -> DefaultClassificationTargetEngine:
    return DefaultClassificationTargetEngine(
        steps=[RoundingDefaultClassificationTargetAdjuster(step=0.5), TieredDefaultClassificationTargetAdjuster(bounds=[478.0, 2673.0, 3185.0, 3738.0], rates=[1.01, 1.05, 0.96, 1.13]), CapDefaultClassificationTargetAdjuster(cap=30580.0), LabelDefaultClassificationTargetAdjuster(factors={"central": 1.05, "retail": 0.73, "west": 1.17})],
        trace=[],
        floor=1.4,
        ceiling=18863.7,
    )


@dataclass
class DefaultClassificationTargetView:
    """How screens and exports show a default classification target."""

    code: str
    label_text: str
    minimum: str
    visible: str
    freshness_hours_text: str
    status_label: str


def to_default_classification_target_view(item: DefaultClassificationTarget) -> DefaultClassificationTargetView:
    return DefaultClassificationTargetView(
        code=item.code,
        label_text=item.label,
        minimum=format(item.minimum, ".2f"),
        visible=f"{item.visible}",
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_default_classification_target_views(
    items: list[DefaultClassificationTarget],
) -> list[DefaultClassificationTargetView]:
    views: list[DefaultClassificationTargetView] = []
    for item in items:
        views.append(to_default_classification_target_view(item))
    return views


def sum_default_classification_target_view(view: DefaultClassificationTargetView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_minimum + float(parsed_freshness_hours)


@dataclass
class DefaultClassificationTargetCoordinator:
    """Moves default classification targets through their life cycle and keeps a journal of what it did."""

    store: DefaultClassificationTargetStore
    validator: DefaultClassificationTargetValidator
    clock: Clock
    journal: list[str]
    engine: DefaultClassificationTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification target {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultClassificationTargetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultClassificationTargetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification target {code} not found")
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


def new_default_classification_target_coordinator(
    store: DefaultClassificationTargetStore,
    clock: Clock,
) -> DefaultClassificationTargetCoordinator:
    return DefaultClassificationTargetCoordinator(
        store=store,
        validator=default_default_classification_target_validator(),
        clock=clock,
        journal=[],
        engine=default_default_classification_target_engine(),
    )


def default_classification_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def default_classification_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55985.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55985.0:
            break
        spent += amount
        accepted += 1
    return accepted
