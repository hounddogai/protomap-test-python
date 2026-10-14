"""Primary join path exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryJoinPathExceptionStatus(StrEnum):
    """Where a primary join path exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryJoinPathException:
    """One primary join path exception, with what the planners need to act on it."""

    code: str
    label: str
    locale: str
    attributes: dict[str, str]
    tags: list[str]
    summary: str
    accuracy: float
    window_days: int
    status: PrimaryJoinPathExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryJoinPathExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryJoinPathExceptionStatus) -> bool:
        match self.status:
            case PrimaryJoinPathExceptionStatus.PROPOSED:
                match next_:
                    case PrimaryJoinPathExceptionStatus.REJECTED | PrimaryJoinPathExceptionStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryJoinPathExceptionStatus.APPROVED:
                match next_:
                    case PrimaryJoinPathExceptionStatus.REJECTED | PrimaryJoinPathExceptionStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryJoinPathExceptionStatus.REJECTED:
                return next_ == PrimaryJoinPathExceptionStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryJoinPathExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary join path exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(self.accuracy - float(self.window_days), 2)

    def copy(self) -> PrimaryJoinPathException:
        return PrimaryJoinPathException(
            code=self.code,
            label=self.label,
            locale=self.locale,
            attributes=self.attributes,
            tags=self.tags,
            summary=self.summary,
            accuracy=self.accuracy,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_join_path_exception(code: str, label: str) -> PrimaryJoinPathException:
    """Starts a primary join path exception in status proposed."""
    return PrimaryJoinPathException(
        code=code,
        label=label,
        locale="",
        attributes={},
        tags=[],
        summary="",
        accuracy=0.0,
        window_days=0,
        status=PrimaryJoinPathExceptionStatus.PROPOSED,
    )


class PrimaryJoinPathExceptionRule(Protocol):
    """A rule a primary join path exception must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryJoinPathException) -> list[str]: ...


@dataclass
class PrimaryJoinPathExceptionTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PrimaryJoinPathException) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PrimaryJoinPathExceptionCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryJoinPathException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryJoinPathExceptionRequiredLabelRule:
    message: str

    def check(self, item: PrimaryJoinPathException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryJoinPathExceptionRequiredLocaleRule:
    message: str

    def check(self, item: PrimaryJoinPathException) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryJoinPathExceptionAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: PrimaryJoinPathException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is not allowed"]
        return []


@dataclass
class PrimaryJoinPathExceptionValidator:
    """Runs every rule of a primary join path exception."""

    rules: list[PrimaryJoinPathExceptionRule]

    def validate(self, item: PrimaryJoinPathException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryJoinPathException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryJoinPathException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_join_path_exception_validator() -> PrimaryJoinPathExceptionValidator:
    return PrimaryJoinPathExceptionValidator(
        rules=[PrimaryJoinPathExceptionTagsLimitRule(max_count=80, banned=[]), PrimaryJoinPathExceptionCodeLengthRule(max_length=3600), PrimaryJoinPathExceptionRequiredLabelRule(message="primary join path exception needs a value"), PrimaryJoinPathExceptionRequiredLocaleRule(message="primary join path exception needs an entry"), PrimaryJoinPathExceptionAllowedSummaryRule(allowed=["scheduled", "adaptive", "regional"])],
    )


class PrimaryJoinPathExceptionStore(Protocol):
    """Keeps primary join path exceptions by code."""

    def find(self, code: str) -> PrimaryJoinPathException | None: ...

    def save(self, item: PrimaryJoinPathException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryJoinPathException]: ...


@dataclass
class MemoryPrimaryJoinPathExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryJoinPathException]
    order: list[str]

    def find(self, code: str) -> PrimaryJoinPathException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryJoinPathException) -> None:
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

    def list(self) -> list[PrimaryJoinPathException]:
        out: list[PrimaryJoinPathException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_join_path_exception_store() -> PrimaryJoinPathExceptionStore:
    return MemoryPrimaryJoinPathExceptionStore(items={}, order=[])


@dataclass
class CachedPrimaryJoinPathExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryJoinPathExceptionStore
    entries: dict[str, PrimaryJoinPathException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryJoinPathException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryJoinPathException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryJoinPathException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryJoinPathException]:
        return self.inner.list()


def new_cached_primary_join_path_exception_store(
    inner: MemoryPrimaryJoinPathExceptionStore,
    ttl: int,
    clock: Clock,
) -> PrimaryJoinPathExceptionStore:
    return CachedPrimaryJoinPathExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryJoinPathExceptionQuery:
    """Selects primary join path exceptions. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryJoinPathException) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryJoinPathException]) -> list[PrimaryJoinPathException]:
        matched: list[PrimaryJoinPathException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_join_path_exceptions(
    store: PrimaryJoinPathExceptionStore,
    query: PrimaryJoinPathExceptionQuery,
) -> list[PrimaryJoinPathException]:
    return query.apply(store.list())


class PrimaryJoinPathExceptionModifier(Protocol):
    """One step of the primary join path exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryJoinPathException, value: float) -> float: ...


@dataclass
class TieredPrimaryJoinPathExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryJoinPathException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryJoinPathExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryJoinPathException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryJoinPathExceptionWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: PrimaryJoinPathException, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class PrimaryJoinPathExceptionEngine:
    """Runs the primary join path exception steps in order and keeps a trace of each."""

    steps: list[PrimaryJoinPathExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryJoinPathException) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryJoinPathException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_join_path_exception_engine() -> PrimaryJoinPathExceptionEngine:
    return PrimaryJoinPathExceptionEngine(
        steps=[TieredPrimaryJoinPathExceptionAdjuster(bounds=[429.0, 1557.0, 8362.0], rates=[0.97, 1.11, 0.85]), RoundingPrimaryJoinPathExceptionAdjuster(step=0.1), PrimaryJoinPathExceptionWindowDaysOffsetAdjuster(weight=0.09)],
        trace=[],
        floor=3.1,
        ceiling=21554.9,
    )


@dataclass
class PrimaryJoinPathExceptionView:
    """How screens and exports show a primary join path exception."""

    code: str
    label: str
    locale: str
    summary: str
    accuracy: str
    window_days_text: str
    status_label: str


def to_primary_join_path_exception_view(item: PrimaryJoinPathException) -> PrimaryJoinPathExceptionView:
    return PrimaryJoinPathExceptionView(
        code=truncate(item.code, 80),
        label=item.label,
        locale=item.locale,
        summary=item.summary,
        accuracy=format(item.accuracy, ".2f"),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_join_path_exception_views(
    items: list[PrimaryJoinPathException],
) -> list[PrimaryJoinPathExceptionView]:
    views: list[PrimaryJoinPathExceptionView] = []
    for item in items:
        views.append(to_primary_join_path_exception_view(item))
    return views


def sum_primary_join_path_exception_view(view: PrimaryJoinPathExceptionView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_window_days = int(view.window_days_text)
    return parsed_accuracy + float(parsed_window_days)


@dataclass
class PrimaryJoinPathExceptionWorkflow:
    """Moves primary join path exceptions through their life cycle and keeps a journal of what it did."""

    store: PrimaryJoinPathExceptionStore
    validator: PrimaryJoinPathExceptionValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryJoinPathExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary join path exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryJoinPathExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary join path exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryJoinPathExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary join path exception {code} not found")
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


def new_primary_join_path_exception_workflow(
    store: PrimaryJoinPathExceptionStore,
    clock: Clock,
) -> PrimaryJoinPathExceptionWorkflow:
    return PrimaryJoinPathExceptionWorkflow(
        store=store,
        validator=default_primary_join_path_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_join_path_exception_engine(),
    )


def merge_primary_join_path_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_join_path_exception(score: float) -> str:
    """Names the band a primary join path exception score falls in."""
    if score < 26.0:
        return "medium"
    if score < 37.1:
        return "ok"
    if score < 81.8:
        return "minimal"
    return "watch"
