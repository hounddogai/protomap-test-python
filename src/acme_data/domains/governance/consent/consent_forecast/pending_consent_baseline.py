"""Pending consent baselines: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingConsentBaselineStatus(StrEnum):
    """Where a pending consent baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingConsentBaseline:
    """One pending consent baseline, with what the planners need to act on it."""

    code: str
    label: str
    currency: str
    phone: str
    contact_email: str
    score: float
    status: PendingConsentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsentBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingConsentBaselineStatus) -> bool:
        match self.status:
            case PendingConsentBaselineStatus.OPEN:
                match next_:
                    case PendingConsentBaselineStatus.IN_REVIEW | PendingConsentBaselineStatus.RESOLVED:
                        return True
                return False
            case PendingConsentBaselineStatus.IN_REVIEW:
                match next_:
                    case PendingConsentBaselineStatus.ARCHIVED:
                        return True
                return False
            case PendingConsentBaselineStatus.RESOLVED:
                match next_:
                    case PendingConsentBaselineStatus.REOPENED | PendingConsentBaselineStatus.ARCHIVED:
                        return True
                return False
            case PendingConsentBaselineStatus.REOPENED:
                return next_ == PendingConsentBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingConsentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consent baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PendingConsentBaseline:
        return PendingConsentBaseline(
            code=self.code,
            label=self.label,
            currency=self.currency,
            phone=self.phone,
            contact_email=self.contact_email,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_consent_baseline(code: str, label: str) -> PendingConsentBaseline:
    """Starts a pending consent baseline in status open."""
    return PendingConsentBaseline(
        code=code,
        label=label,
        currency="",
        phone="",
        contact_email="",
        score=0.0,
        status=PendingConsentBaselineStatus.OPEN,
    )


class PendingConsentBaselineRule(Protocol):
    """A rule a pending consent baseline must pass. Check returns its problems, or none."""

    def check(self, item: PendingConsentBaseline) -> list[str]: ...


@dataclass
class PendingConsentBaselineScoreRangeRule:
    min: float
    max: float

    def check(self, item: PendingConsentBaseline) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class PendingConsentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: PendingConsentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingConsentBaselineCodeLengthRule:
    max_length: int

    def check(self, item: PendingConsentBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConsentBaselineRequiredLabelRule:
    message: str

    def check(self, item: PendingConsentBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentBaselineValidator:
    """Runs every rule of a pending consent baseline."""

    rules: list[PendingConsentBaselineRule]

    def validate(self, item: PendingConsentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingConsentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConsentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_consent_baseline_validator() -> PendingConsentBaselineValidator:
    return PendingConsentBaselineValidator(
        rules=[PendingConsentBaselineScoreRangeRule(min=7.9, max=181.7), PendingConsentBaselineCodePrefixRule(prefix="REF"), PendingConsentBaselineCodeLengthRule(max_length=16), PendingConsentBaselineRequiredLabelRule(message="pending consent baseline needs this field")],
    )


class PendingConsentBaselineStore(Protocol):
    """Keeps pending consent baselines by code."""

    def find(self, code: str) -> PendingConsentBaseline | None: ...

    def save(self, item: PendingConsentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsentBaseline]: ...


@dataclass
class MemoryPendingConsentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsentBaseline]
    order: list[str]

    def find(self, code: str) -> PendingConsentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsentBaseline) -> None:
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

    def list(self) -> list[PendingConsentBaseline]:
        out: list[PendingConsentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consent_baseline_store() -> PendingConsentBaselineStore:
    return MemoryPendingConsentBaselineStore(items={}, order=[])


@dataclass
class CachedPendingConsentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsentBaselineStore
    entries: dict[str, PendingConsentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsentBaseline]:
        return self.inner.list()


def new_cached_pending_consent_baseline_store(
    inner: MemoryPendingConsentBaselineStore,
    ttl: int,
    clock: Clock,
) -> PendingConsentBaselineStore:
    return CachedPendingConsentBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsentBaselineQuery:
    """Selects pending consent baselines. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsentBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsentBaseline]) -> list[PendingConsentBaseline]:
        matched: list[PendingConsentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consent_baselines(
    store: PendingConsentBaselineStore,
    query: PendingConsentBaselineQuery,
) -> list[PendingConsentBaseline]:
    return query.apply(store.list())


class PendingConsentBaselineModifier(Protocol):
    """One step of the pending consent baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingConsentBaseline, value: float) -> float: ...


@dataclass
class TieredPendingConsentBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingConsentBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingConsentBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingConsentBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingConsentBaselineScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PendingConsentBaseline, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PendingConsentBaselineEngine:
    """Runs the pending consent baseline steps in order and keeps a trace of each."""

    steps: list[PendingConsentBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingConsentBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingConsentBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_consent_baseline_engine() -> PendingConsentBaselineEngine:
    return PendingConsentBaselineEngine(
        steps=[TieredPendingConsentBaselineAdjuster(bounds=[1279.0, 4470.0, 6890.0], rates=[1.01, 1.02, 1.05]), PercentPendingConsentBaselineAdjuster(percent=6.2), PendingConsentBaselineScoreOffsetAdjuster(weight=1.46)],
        trace=[],
        floor=4.3,
        ceiling=95727.8,
    )


@dataclass
class PendingConsentBaselineView:
    """How screens and exports show a pending consent baseline."""

    code: str
    label: str
    currency_text: str
    phone: str
    contact_email_text: str
    score_text: str
    status_label: str


def to_pending_consent_baseline_view(item: PendingConsentBaseline) -> PendingConsentBaselineView:
    return PendingConsentBaselineView(
        code=item.code,
        label=item.label,
        currency_text=item.currency,
        phone=truncate(item.phone, 40),
        contact_email_text=truncate(item.contact_email, 64),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_consent_baseline_views(items: list[PendingConsentBaseline]) -> list[PendingConsentBaselineView]:
    views: list[PendingConsentBaselineView] = []
    for item in items:
        views.append(to_pending_consent_baseline_view(item))
    return views


def sum_pending_consent_baseline_view(view: PendingConsentBaselineView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class PendingConsentBaselineService:
    """Moves pending consent baselines through their life cycle and keeps a journal of what it did."""

    store: PendingConsentBaselineStore
    validator: PendingConsentBaselineValidator
    clock: Clock
    journal: list[str]
    engine: PendingConsentBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending consent baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingConsentBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending consent baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingConsentBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending consent baseline {code} not found")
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


def new_pending_consent_baseline_service(
    store: PendingConsentBaselineStore,
    clock: Clock,
) -> PendingConsentBaselineService:
    return PendingConsentBaselineService(
        store=store,
        validator=default_pending_consent_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_consent_baseline_engine(),
    )


def merge_pending_consent_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_pending_consent_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-consent-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_consent_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
