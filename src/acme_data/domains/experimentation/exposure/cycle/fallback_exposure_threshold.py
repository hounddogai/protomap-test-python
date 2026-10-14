"""Fallback exposure thresholds: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FallbackExposureThresholdStatus(StrEnum):
    """Where a fallback exposure threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackExposureThreshold:
    """A fallback exposure threshold as the exposure team keeps it."""

    code: str
    name: str
    score: float
    label: str
    title: str
    status: FallbackExposureThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExposureThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackExposureThresholdStatus) -> bool:
        match self.status:
            case FallbackExposureThresholdStatus.PROPOSED:
                return next_ == FallbackExposureThresholdStatus.APPROVED or next_ == FallbackExposureThresholdStatus.WITHDRAWN
            case FallbackExposureThresholdStatus.APPROVED:
                return next_ == FallbackExposureThresholdStatus.REJECTED or next_ == FallbackExposureThresholdStatus.WITHDRAWN
            case FallbackExposureThresholdStatus.REJECTED:
                match next_:
                    case FallbackExposureThresholdStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackExposureThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback exposure threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> FallbackExposureThreshold:
        return FallbackExposureThreshold(
            code=self.code,
            name=self.name,
            score=self.score,
            label=self.label,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_exposure_threshold(code: str, name: str) -> FallbackExposureThreshold:
    """Starts a fallback exposure threshold in status proposed."""
    return FallbackExposureThreshold(
        code=code,
        name=name,
        score=0.0,
        label="",
        title="",
        status=FallbackExposureThresholdStatus.PROPOSED,
    )


class FallbackExposureThresholdRule(Protocol):
    """A rule a fallback exposure threshold must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExposureThreshold) -> list[str]: ...


@dataclass
class FallbackExposureThresholdRequiredLabelRule:
    message: str

    def check(self, item: FallbackExposureThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExposureThresholdCodeLengthRule:
    max_length: int

    def check(self, item: FallbackExposureThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExposureThresholdRequiredTitleRule:
    message: str

    def check(self, item: FallbackExposureThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExposureThresholdRequiredCodeRule:
    message: str

    def check(self, item: FallbackExposureThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExposureThresholdCodePrefixRule:
    prefix: str

    def check(self, item: FallbackExposureThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackExposureThresholdScoreRangeRule:
    min: float
    max: float

    def check(self, item: FallbackExposureThreshold) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class FallbackExposureThresholdValidator:
    """Runs every rule of a fallback exposure threshold."""

    rules: list[FallbackExposureThresholdRule]

    def validate(self, item: FallbackExposureThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackExposureThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExposureThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_exposure_threshold_validator() -> FallbackExposureThresholdValidator:
    return FallbackExposureThresholdValidator(
        rules=[FallbackExposureThresholdRequiredLabelRule(message="fallback exposure threshold needs an entry"), FallbackExposureThresholdCodeLengthRule(max_length=1000), FallbackExposureThresholdRequiredTitleRule(message="fallback exposure threshold needs an entry"), FallbackExposureThresholdRequiredCodeRule(message="fallback exposure threshold needs a value"), FallbackExposureThresholdCodePrefixRule(prefix="OPS"), FallbackExposureThresholdScoreRangeRule(min=0.5, max=1301.5)],
    )


class FallbackExposureThresholdStore(Protocol):
    """Keeps fallback exposure thresholds by code."""

    def find(self, code: str) -> FallbackExposureThreshold | None: ...

    def save(self, item: FallbackExposureThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExposureThreshold]: ...


@dataclass
class MemoryFallbackExposureThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExposureThreshold]
    order: list[str]

    def find(self, code: str) -> FallbackExposureThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExposureThreshold) -> None:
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

    def list(self) -> list[FallbackExposureThreshold]:
        out: list[FallbackExposureThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_exposure_threshold_store() -> FallbackExposureThresholdStore:
    return MemoryFallbackExposureThresholdStore(items={}, order=[])


@dataclass
class CachedFallbackExposureThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExposureThresholdStore
    entries: dict[str, FallbackExposureThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExposureThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExposureThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExposureThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExposureThreshold]:
        return self.inner.list()


def new_cached_fallback_exposure_threshold_store(
    inner: MemoryFallbackExposureThresholdStore,
    ttl: int,
    clock: Clock,
) -> FallbackExposureThresholdStore:
    return CachedFallbackExposureThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExposureThresholdQuery:
    """Selects fallback exposure thresholds. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExposureThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExposureThreshold]) -> list[FallbackExposureThreshold]:
        matched: list[FallbackExposureThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_exposure_thresholds(
    store: FallbackExposureThresholdStore,
    query: FallbackExposureThresholdQuery,
) -> list[FallbackExposureThreshold]:
    return query.apply(store.list())


@dataclass
class FallbackExposureThresholdView:
    """How screens and exports show a fallback exposure threshold."""

    code_text: str
    name: str
    score: str
    label: str
    title: str
    status_label: str


def to_fallback_exposure_threshold_view(item: FallbackExposureThreshold) -> FallbackExposureThresholdView:
    return FallbackExposureThresholdView(
        code_text=item.code,
        name=item.name,
        score=format(item.score, ".2f"),
        label=item.label,
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_exposure_threshold_views(
    items: list[FallbackExposureThreshold],
) -> list[FallbackExposureThresholdView]:
    views: list[FallbackExposureThresholdView] = []
    for item in items:
        views.append(to_fallback_exposure_threshold_view(item))
    return views


def sum_fallback_exposure_threshold_view(view: FallbackExposureThresholdView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class FallbackExposureThresholdService:
    """Moves fallback exposure thresholds through their life cycle and keeps a journal of what it did."""

    store: FallbackExposureThresholdStore
    validator: FallbackExposureThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback exposure threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackExposureThresholdStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback exposure threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackExposureThresholdStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_fallback_exposure_threshold_service(
    store: FallbackExposureThresholdStore,
    clock: Clock,
) -> FallbackExposureThresholdService:
    return FallbackExposureThresholdService(
        store=store,
        validator=default_fallback_exposure_threshold_validator(),
        clock=clock,
        journal=[],
    )


def classify_fallback_exposure_threshold(score: float) -> str:
    """Names the band a fallback exposure threshold score falls in."""
    if score < 31.8:
        return "elevated"
    if score < 83.7:
        return "minimal"
    return "critical"


def fallback_exposure_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def fallback_exposure_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
