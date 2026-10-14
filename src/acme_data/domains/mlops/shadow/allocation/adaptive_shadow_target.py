"""Adaptive shadow targets: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveShadowTargetStatus(StrEnum):
    """Where a adaptive shadow target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveShadowTarget:
    """One adaptive shadow target, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    grace_days: int
    retries: int
    status: AdaptiveShadowTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveShadowTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveShadowTargetStatus) -> bool:
        match self.status:
            case AdaptiveShadowTargetStatus.OPEN:
                match next_:
                    case AdaptiveShadowTargetStatus.RESOLVED | AdaptiveShadowTargetStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveShadowTargetStatus.IN_REVIEW:
                return next_ == AdaptiveShadowTargetStatus.RESOLVED
            case AdaptiveShadowTargetStatus.RESOLVED:
                match next_:
                    case AdaptiveShadowTargetStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveShadowTargetStatus.REOPENED:
                return next_ == AdaptiveShadowTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveShadowTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive shadow target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.retries) - self.ratio, 2)

    def copy(self) -> AdaptiveShadowTarget:
        return AdaptiveShadowTarget(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            grace_days=self.grace_days,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_shadow_target(code: str, label: str) -> AdaptiveShadowTarget:
    """Starts a adaptive shadow target in status open."""
    return AdaptiveShadowTarget(
        code=code,
        label=label,
        ratio=0.0,
        grace_days=0,
        retries=0,
        status=AdaptiveShadowTargetStatus.OPEN,
    )


class AdaptiveShadowTargetRule(Protocol):
    """A rule a adaptive shadow target must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveShadowTarget) -> list[str]: ...


@dataclass
class AdaptiveShadowTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveShadowTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class AdaptiveShadowTargetRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveShadowTarget) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveShadowTargetRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveShadowTarget) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveShadowTargetCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveShadowTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveShadowTargetRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveShadowTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveShadowTargetCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveShadowTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveShadowTargetValidator:
    """Runs every rule of a adaptive shadow target."""

    rules: list[AdaptiveShadowTargetRule]

    def validate(self, item: AdaptiveShadowTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveShadowTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveShadowTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_shadow_target_validator() -> AdaptiveShadowTargetValidator:
    return AdaptiveShadowTargetValidator(
        rules=[AdaptiveShadowTargetAllowedCodeRule(allowed=["capped"]), AdaptiveShadowTargetRatioRangeRule(min=5.8, max=1672.1), AdaptiveShadowTargetRetriesRangeRule(min=16, max=3600), AdaptiveShadowTargetCodeLengthRule(max_length=86400), AdaptiveShadowTargetRequiredLabelRule(message="adaptive shadow target needs an entry"), AdaptiveShadowTargetCodePrefixRule(prefix="ACM")],
    )


class AdaptiveShadowTargetStore(Protocol):
    """Keeps adaptive shadow targets by code."""

    def find(self, code: str) -> AdaptiveShadowTarget | None: ...

    def save(self, item: AdaptiveShadowTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveShadowTarget]: ...


@dataclass
class MemoryAdaptiveShadowTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveShadowTarget]
    order: list[str]

    def find(self, code: str) -> AdaptiveShadowTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveShadowTarget) -> None:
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

    def list(self) -> list[AdaptiveShadowTarget]:
        out: list[AdaptiveShadowTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_shadow_target_store() -> AdaptiveShadowTargetStore:
    return MemoryAdaptiveShadowTargetStore(items={}, order=[])


@dataclass
class CachedAdaptiveShadowTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveShadowTargetStore
    entries: dict[str, AdaptiveShadowTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveShadowTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveShadowTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveShadowTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveShadowTarget]:
        return self.inner.list()


def new_cached_adaptive_shadow_target_store(
    inner: MemoryAdaptiveShadowTargetStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveShadowTargetStore:
    return CachedAdaptiveShadowTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveShadowTargetQuery:
    """Selects adaptive shadow targets. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveShadowTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveShadowTarget]) -> list[AdaptiveShadowTarget]:
        matched: list[AdaptiveShadowTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_shadow_targets(
    store: AdaptiveShadowTargetStore,
    query: AdaptiveShadowTargetQuery,
) -> list[AdaptiveShadowTarget]:
    return query.apply(store.list())


class AdaptiveShadowTargetStep(Protocol):
    """One step of the adaptive shadow target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveShadowTarget, value: float) -> float: ...


@dataclass
class MinimumAdaptiveShadowTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveShadowTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveShadowTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveShadowTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveShadowTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveShadowTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveShadowTargetEngine:
    """Runs the adaptive shadow target steps in order and keeps a trace of each."""

    steps: list[AdaptiveShadowTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveShadowTarget) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveShadowTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_shadow_target_engine() -> AdaptiveShadowTargetEngine:
    return AdaptiveShadowTargetEngine(
        steps=[MinimumAdaptiveShadowTargetAdjuster(minimum=27.6), RoundingAdaptiveShadowTargetAdjuster(step=1.0), TieredAdaptiveShadowTargetAdjuster(bounds=[1251.0, 6364.0], rates=[1.06, 0.94])],
        trace=[],
        floor=4.5,
        ceiling=62013.2,
    )


@dataclass
class AdaptiveShadowTargetView:
    """How screens and exports show a adaptive shadow target."""

    code: str
    label: str
    ratio: str
    grace_days_text: str
    retries: str
    status_label: str


def to_adaptive_shadow_target_view(item: AdaptiveShadowTarget) -> AdaptiveShadowTargetView:
    return AdaptiveShadowTargetView(
        code=item.code,
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        grace_days_text=str(item.grace_days),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_shadow_target_views(items: list[AdaptiveShadowTarget]) -> list[AdaptiveShadowTargetView]:
    views: list[AdaptiveShadowTargetView] = []
    for item in items:
        views.append(to_adaptive_shadow_target_view(item))
    return views


def sum_adaptive_shadow_target_view(view: AdaptiveShadowTargetView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_grace_days = int(view.grace_days_text)
    parsed_retries = int(view.retries)
    return parsed_ratio + float(parsed_grace_days) + float(parsed_retries)


@dataclass
class AdaptiveShadowTargetManager:
    """Moves adaptive shadow targets through their life cycle and keeps a journal of what it did."""

    store: AdaptiveShadowTargetStore
    validator: AdaptiveShadowTargetValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveShadowTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive shadow target {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveShadowTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive shadow target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveShadowTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive shadow target {code} not found")
        result = self.engine.price(item)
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


def new_adaptive_shadow_target_manager(
    store: AdaptiveShadowTargetStore,
    clock: Clock,
) -> AdaptiveShadowTargetManager:
    return AdaptiveShadowTargetManager(
        store=store,
        validator=default_adaptive_shadow_target_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_shadow_target_engine(),
    )


def adaptive_shadow_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87660.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87660.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_shadow_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_adaptive_shadow_target(score: float) -> str:
    """Names the band a adaptive shadow target score falls in."""
    if score < 1.8:
        return "ok"
    if score < 20.2:
        return "critical"
    if score < 42.9:
        return "elevated"
    if score < 88.8:
        return "watch"
    return "medium"
