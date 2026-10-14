"""Consent windows: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.variance.consent_variance import ConsentVariance, consent_variance_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ConsentWindowStatus(StrEnum):
    """Where a consent window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsentWindow:
    """A consent window. Its code is unique within a tenant."""

    code: str
    title: str
    source: str
    retries: int
    currency: str
    ratio: float
    rate: float
    notes: str
    external_ref: str
    status: ConsentWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsentWindowStatus) -> bool:
        match self.status:
            case ConsentWindowStatus.PROPOSED:
                return next_ == ConsentWindowStatus.APPROVED or next_ == ConsentWindowStatus.WITHDRAWN
            case ConsentWindowStatus.APPROVED:
                match next_:
                    case ConsentWindowStatus.REJECTED | ConsentWindowStatus.WITHDRAWN:
                        return True
                return False
            case ConsentWindowStatus.REJECTED:
                match next_:
                    case ConsentWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consent window'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.ratio * float(self.retries), 2)

    def copy(self) -> ConsentWindow:
        return ConsentWindow(
            code=self.code,
            title=self.title,
            source=self.source,
            retries=self.retries,
            currency=self.currency,
            ratio=self.ratio,
            rate=self.rate,
            notes=self.notes,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_consent_window(code: str, title: str) -> ConsentWindow:
    """Starts a consent window in status proposed."""
    return ConsentWindow(
        code=code,
        title=title,
        source="",
        retries=0,
        currency="",
        ratio=0.0,
        rate=0.0,
        notes="",
        external_ref="",
        status=ConsentWindowStatus.PROPOSED,
    )


class ConsentWindowRule(Protocol):
    """A rule a consent window must pass. Check returns its problems, or none."""

    def check(self, item: ConsentWindow) -> list[str]: ...


@dataclass
class ConsentWindowCodePrefixRule:
    prefix: str

    def check(self, item: ConsentWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentWindowRequiredCurrencyRule:
    message: str

    def check(self, item: ConsentWindow) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentWindowRequiredCodeRule:
    message: str

    def check(self, item: ConsentWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentWindowSourceLengthRule:
    max_length: int

    def check(self, item: ConsentWindow) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentWindowRequiredTitleRule:
    message: str

    def check(self, item: ConsentWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentWindowRequiredSourceRule:
    message: str

    def check(self, item: ConsentWindow) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentWindowValidator:
    """Runs every rule of a consent window."""

    rules: list[ConsentWindowRule]

    def validate(self, item: ConsentWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_window_validator() -> ConsentWindowValidator:
    return ConsentWindowValidator(
        rules=[ConsentWindowCodePrefixRule(prefix="OPS"), ConsentWindowRequiredCurrencyRule(message="consent window needs this field"), ConsentWindowRequiredCodeRule(message="consent window needs a value"), ConsentWindowSourceLengthRule(max_length=16), ConsentWindowRequiredTitleRule(message="consent window needs an entry"), ConsentWindowRequiredSourceRule(message="consent window needs a value")],
    )


class ConsentWindowStore(Protocol):
    """Keeps consent windows by code."""

    def find(self, code: str) -> ConsentWindow | None: ...

    def save(self, item: ConsentWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentWindow]: ...


@dataclass
class MemoryConsentWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentWindow]
    order: list[str]

    def find(self, code: str) -> ConsentWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentWindow) -> None:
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

    def list(self) -> list[ConsentWindow]:
        out: list[ConsentWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_window_store() -> ConsentWindowStore:
    return MemoryConsentWindowStore(items={}, order=[])


@dataclass
class CachedConsentWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentWindowStore
    entries: dict[str, ConsentWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentWindow]:
        return self.inner.list()


def new_cached_consent_window_store(inner: MemoryConsentWindowStore, ttl: int, clock: Clock) -> ConsentWindowStore:
    return CachedConsentWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentWindowQuery:
    """Selects consent windows. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentWindow]) -> list[ConsentWindow]:
        matched: list[ConsentWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_windows(store: ConsentWindowStore, query: ConsentWindowQuery) -> list[ConsentWindow]:
    return query.apply(store.list())


class ConsentWindowAdjuster(Protocol):
    """One step of the consent window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentWindow, value: float) -> float: ...


@dataclass
class ConsentWindowRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ConsentWindow, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class CapConsentWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedConsentWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsentWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConsentWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsentWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsentWindowEngine:
    """Runs the consent window steps in order and keeps a trace of each."""

    steps: list[ConsentWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentWindow) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_window_engine(flags: Registry) -> ConsentWindowEngine:
    return ConsentWindowEngine(
        steps=[ConsentWindowRatioOffsetAdjuster(weight=0.7), CapConsentWindowAdjuster(cap=38666.0), FlaggedConsentWindowAdjuster(flags=flags, flag="consent-window-fallback", percent=7.3), MinimumConsentWindowAdjuster(minimum=22.1), PercentConsentWindowAdjuster(percent=-9.6), RoundingConsentWindowAdjuster(step=0.1)],
        trace=[],
        floor=3.1,
        ceiling=12464.2,
    )


@dataclass
class ConsentWindowView:
    """How screens and exports show a consent window."""

    code_text: str
    title: str
    source_text: str
    retries: str
    currency: str
    ratio: str
    rate: str
    notes: str
    external_ref_text: str
    status_label: str


def to_consent_window_view(item: ConsentWindow) -> ConsentWindowView:
    return ConsentWindowView(
        code_text=truncate(item.code, 64),
        title=item.title,
        source_text=item.source,
        retries=str(item.retries),
        currency=truncate(item.currency, 40),
        ratio=format(item.ratio, ".2f"),
        rate=format(item.rate, ".2f"),
        notes=item.notes,
        external_ref_text=truncate(item.external_ref, 80),
        status_label=f"{item.status}".upper(),
    )


def to_consent_window_views(items: list[ConsentWindow]) -> list[ConsentWindowView]:
    views: list[ConsentWindowView] = []
    for item in items:
        views.append(to_consent_window_view(item))
    return views


def sum_consent_window_view(view: ConsentWindowView) -> float:
    parsed_retries = int(view.retries)
    parsed_ratio = float(view.ratio)
    parsed_rate = float(view.rate)
    return float(parsed_retries) + parsed_ratio + parsed_rate


@dataclass
class ConsentWindowCoordinator:
    """Moves consent windows through their life cycle and keeps a journal of what it did."""

    store: ConsentWindowStore
    validator: ConsentWindowValidator
    clock: Clock
    journal: list[str]
    engine: ConsentWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentWindowStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentWindowStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_consent_window_coordinator(
    store: ConsentWindowStore,
    clock: Clock,
    flags: Registry,
) -> ConsentWindowCoordinator:
    return ConsentWindowCoordinator(
        store=store,
        validator=default_consent_window_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_window_engine(flags),
    )


def consent_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def consent_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_consent_variances_for_window(items: list[ConsentVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_consent_windows_from_variance(items: list[ConsentVariance]) -> list[ConsentWindow]:
    out: list[ConsentWindow] = []
    for item in items:
        derived = new_consent_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_consent_window(item: ConsentWindow) -> float:
    return consent_variance_weight(7, True)
