"""Adaptive dead letter targets: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.assignment.consumer_lag_exception import ConsumerLagException
from acme_data.domains.streaming.consumer_lag.assignment.tiered_consumer_lag_milestone import (
    normalize_tiered_consumer_lag_milestone_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveDeadLetterTargetStatus(StrEnum):
    """Where a adaptive dead letter target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveDeadLetterTarget:
    """One adaptive dead letter target, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    external_ref: str
    null_ratio: float
    tags: list[str]
    notes: str
    status: AdaptiveDeadLetterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeadLetterTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeadLetterTargetStatus) -> bool:
        match self.status:
            case AdaptiveDeadLetterTargetStatus.OPEN:
                match next_:
                    case AdaptiveDeadLetterTargetStatus.RESOLVED:
                        return True
                return False
            case AdaptiveDeadLetterTargetStatus.IN_REVIEW:
                return next_ == AdaptiveDeadLetterTargetStatus.REOPENED or next_ == AdaptiveDeadLetterTargetStatus.ARCHIVED
            case AdaptiveDeadLetterTargetStatus.RESOLVED:
                return next_ == AdaptiveDeadLetterTargetStatus.REOPENED or next_ == AdaptiveDeadLetterTargetStatus.ARCHIVED
            case AdaptiveDeadLetterTargetStatus.REOPENED:
                match next_:
                    case AdaptiveDeadLetterTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDeadLetterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive dead letter target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> AdaptiveDeadLetterTarget:
        return AdaptiveDeadLetterTarget(
            code=self.code,
            label=self.label,
            phone=self.phone,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            tags=self.tags,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_dead_letter_target(code: str, label: str) -> AdaptiveDeadLetterTarget:
    """Starts a adaptive dead letter target in status open."""
    return AdaptiveDeadLetterTarget(
        code=code,
        label=label,
        phone="",
        external_ref="",
        null_ratio=0.0,
        tags=[],
        notes="",
        status=AdaptiveDeadLetterTargetStatus.OPEN,
    )


class AdaptiveDeadLetterTargetRule(Protocol):
    """A rule a adaptive dead letter target must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDeadLetterTarget) -> list[str]: ...


@dataclass
class AdaptiveDeadLetterTargetRequiredPhoneRule:
    message: str

    def check(self, item: AdaptiveDeadLetterTarget) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeadLetterTargetTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AdaptiveDeadLetterTarget) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AdaptiveDeadLetterTargetRequiredExternalRefRule:
    message: str

    def check(self, item: AdaptiveDeadLetterTarget) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeadLetterTargetPhoneLengthRule:
    max_length: int

    def check(self, item: AdaptiveDeadLetterTarget) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDeadLetterTargetExternalRefLengthRule:
    max_length: int

    def check(self, item: AdaptiveDeadLetterTarget) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDeadLetterTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveDeadLetterTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class AdaptiveDeadLetterTargetValidator:
    """Runs every rule of a adaptive dead letter target."""

    rules: list[AdaptiveDeadLetterTargetRule]

    def validate(self, item: AdaptiveDeadLetterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDeadLetterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDeadLetterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_dead_letter_target_validator() -> AdaptiveDeadLetterTargetValidator:
    return AdaptiveDeadLetterTargetValidator(
        rules=[AdaptiveDeadLetterTargetRequiredPhoneRule(message="adaptive dead letter target needs an entry"), AdaptiveDeadLetterTargetTagsLimitRule(max_count=80, banned=["primary", "pending", "global"]), AdaptiveDeadLetterTargetRequiredExternalRefRule(message="adaptive dead letter target needs an entry"), AdaptiveDeadLetterTargetPhoneLengthRule(max_length=64), AdaptiveDeadLetterTargetExternalRefLengthRule(max_length=86400), AdaptiveDeadLetterTargetAllowedCodeRule(allowed=["lenient", "batched"])],
    )


class AdaptiveDeadLetterTargetStore(Protocol):
    """Keeps adaptive dead letter targets by code."""

    def find(self, code: str) -> AdaptiveDeadLetterTarget | None: ...

    def save(self, item: AdaptiveDeadLetterTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDeadLetterTarget]: ...


@dataclass
class MemoryAdaptiveDeadLetterTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDeadLetterTarget]
    order: list[str]

    def find(self, code: str) -> AdaptiveDeadLetterTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDeadLetterTarget) -> None:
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

    def list(self) -> list[AdaptiveDeadLetterTarget]:
        out: list[AdaptiveDeadLetterTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_dead_letter_target_store() -> AdaptiveDeadLetterTargetStore:
    return MemoryAdaptiveDeadLetterTargetStore(items={}, order=[])


@dataclass
class CachedAdaptiveDeadLetterTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDeadLetterTargetStore
    entries: dict[str, AdaptiveDeadLetterTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDeadLetterTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDeadLetterTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDeadLetterTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDeadLetterTarget]:
        return self.inner.list()


def new_cached_adaptive_dead_letter_target_store(
    inner: MemoryAdaptiveDeadLetterTargetStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDeadLetterTargetStore:
    return CachedAdaptiveDeadLetterTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDeadLetterTargetQuery:
    """Selects adaptive dead letter targets. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDeadLetterTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDeadLetterTarget]) -> list[AdaptiveDeadLetterTarget]:
        matched: list[AdaptiveDeadLetterTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_dead_letter_targets(
    store: AdaptiveDeadLetterTargetStore,
    query: AdaptiveDeadLetterTargetQuery,
) -> list[AdaptiveDeadLetterTarget]:
    return query.apply(store.list())


class AdaptiveDeadLetterTargetFactor(Protocol):
    """One step of the adaptive dead letter target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDeadLetterTarget, value: float) -> float: ...


@dataclass
class PercentAdaptiveDeadLetterTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDeadLetterTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveDeadLetterTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDeadLetterTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptiveDeadLetterTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveDeadLetterTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveDeadLetterTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveDeadLetterTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelAdaptiveDeadLetterTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveDeadLetterTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveDeadLetterTargetEngine:
    """Runs the adaptive dead letter target steps in order and keeps a trace of each."""

    steps: list[AdaptiveDeadLetterTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveDeadLetterTarget) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveDeadLetterTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_dead_letter_target_engine(flags: Registry) -> AdaptiveDeadLetterTargetEngine:
    return AdaptiveDeadLetterTargetEngine(
        steps=[PercentAdaptiveDeadLetterTargetAdjuster(percent=-3.9), TieredAdaptiveDeadLetterTargetAdjuster(bounds=[3812.0, 6398.0], rates=[1.16, 0.95]), FlaggedAdaptiveDeadLetterTargetAdjuster(flags=flags, flag="adaptive-dead-letter-target-primary", percent=-5.7), RoundingAdaptiveDeadLetterTargetAdjuster(step=0.5), LabelAdaptiveDeadLetterTargetAdjuster(factors={"retail": 1.02, "north": 0.86, "online": 0.74})],
        trace=[],
        floor=4.1,
        ceiling=86022.9,
    )


@dataclass
class AdaptiveDeadLetterTargetView:
    """How screens and exports show a adaptive dead letter target."""

    code_text: str
    label_text: str
    phone: str
    external_ref: str
    null_ratio: str
    notes: str
    status_label: str


def to_adaptive_dead_letter_target_view(item: AdaptiveDeadLetterTarget) -> AdaptiveDeadLetterTargetView:
    return AdaptiveDeadLetterTargetView(
        code_text=item.code,
        label_text=truncate(item.label, 64),
        phone=item.phone,
        external_ref=item.external_ref,
        null_ratio=format(item.null_ratio, ".2f"),
        notes=truncate(item.notes, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_dead_letter_target_views(
    items: list[AdaptiveDeadLetterTarget],
) -> list[AdaptiveDeadLetterTargetView]:
    views: list[AdaptiveDeadLetterTargetView] = []
    for item in items:
        views.append(to_adaptive_dead_letter_target_view(item))
    return views


def sum_adaptive_dead_letter_target_view(view: AdaptiveDeadLetterTargetView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    return parsed_null_ratio


@dataclass
class AdaptiveDeadLetterTargetCoordinator:
    """Moves adaptive dead letter targets through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDeadLetterTargetStore
    validator: AdaptiveDeadLetterTargetValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDeadLetterTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter target {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDeadLetterTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDeadLetterTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter target {code} not found")
        result = self.engine.compute(item)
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


def new_adaptive_dead_letter_target_coordinator(
    store: AdaptiveDeadLetterTargetStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveDeadLetterTargetCoordinator:
    return AdaptiveDeadLetterTargetCoordinator(
        store=store,
        validator=default_adaptive_dead_letter_target_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_dead_letter_target_engine(flags),
    )


def adaptive_dead_letter_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_adaptive_dead_letter_target(score: float) -> str:
    """Names the band a adaptive dead letter target score falls in."""
    if score < 28.9:
        return "low"
    if score < 32.8:
        return "critical"
    if score < 54.7:
        return "watch"
    if score < 82.3:
        return "medium"
    return "elevated"


def normalize_adaptive_dead_letter_target_code(code: str) -> str:
    """Puts a adaptive dead letter target code in its canonical ADLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ADLT-"):
        return clean
    return f"ADLT-{clean.replace(' ', '-')}"


def summarize_consumer_lag_exceptions_for_target(items: list[ConsumerLagException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_adaptive_dead_letter_targets_from_exception(
    items: list[ConsumerLagException],
) -> list[AdaptiveDeadLetterTarget]:
    out: list[AdaptiveDeadLetterTarget] = []
    for item in items:
        derived = new_adaptive_dead_letter_target(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_adaptive_dead_letter_target(item: AdaptiveDeadLetterTarget) -> str:
    return normalize_tiered_consumer_lag_milestone_code(item.code)
