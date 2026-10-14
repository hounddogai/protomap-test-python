"""Expectation estimates: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ExpectationEstimateStatus(StrEnum):
    """Where a expectation estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExpectationEstimate:
    """The record of a expectation estimate and its current status."""

    code: str
    title: str
    tags: list[str]
    sample_rate: float
    score: float
    maximum: float
    watermark: int
    status: ExpectationEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExpectationEstimateStatus) -> bool:
        match self.status:
            case ExpectationEstimateStatus.PROPOSED:
                return next_ == ExpectationEstimateStatus.REJECTED
            case ExpectationEstimateStatus.APPROVED:
                match next_:
                    case ExpectationEstimateStatus.REJECTED:
                        return True
                return False
            case ExpectationEstimateStatus.REJECTED:
                match next_:
                    case ExpectationEstimateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.watermark) + self.maximum, 2)

    def copy(self) -> ExpectationEstimate:
        return ExpectationEstimate(
            code=self.code,
            title=self.title,
            tags=self.tags,
            sample_rate=self.sample_rate,
            score=self.score,
            maximum=self.maximum,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_expectation_estimate(code: str, title: str) -> ExpectationEstimate:
    """Starts a expectation estimate in status proposed."""
    return ExpectationEstimate(
        code=code,
        title=title,
        tags=[],
        sample_rate=0.0,
        score=0.0,
        maximum=0.0,
        watermark=0,
        status=ExpectationEstimateStatus.PROPOSED,
    )


class ExpectationEstimateRule(Protocol):
    """A rule a expectation estimate must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationEstimate) -> list[str]: ...


@dataclass
class ExpectationEstimateAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ExpectationEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class ExpectationEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationEstimateSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationEstimate) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationEstimateRequiredCodeRule:
    message: str

    def check(self, item: ExpectationEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationEstimateValidator:
    """Runs every rule of a expectation estimate."""

    rules: list[ExpectationEstimateRule]

    def validate(self, item: ExpectationEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_estimate_validator() -> ExpectationEstimateValidator:
    return ExpectationEstimateValidator(
        rules=[ExpectationEstimateAllowedTitleRule(allowed=["legacy", "default", "batched"]), ExpectationEstimateCodePrefixRule(prefix="REF"), ExpectationEstimateSampleRateRangeRule(min=5.4, max=2599.4), ExpectationEstimateRequiredCodeRule(message="expectation estimate needs this field")],
    )


class ExpectationEstimateStore(Protocol):
    """Keeps expectation estimates by code."""

    def find(self, code: str) -> ExpectationEstimate | None: ...

    def save(self, item: ExpectationEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationEstimate]: ...


@dataclass
class MemoryExpectationEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationEstimate]
    order: list[str]

    def find(self, code: str) -> ExpectationEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationEstimate) -> None:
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

    def list(self) -> list[ExpectationEstimate]:
        out: list[ExpectationEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_estimate_store() -> ExpectationEstimateStore:
    return MemoryExpectationEstimateStore(items={}, order=[])


@dataclass
class CachedExpectationEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationEstimateStore
    entries: dict[str, ExpectationEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationEstimate]:
        return self.inner.list()


def new_cached_expectation_estimate_store(
    inner: MemoryExpectationEstimateStore,
    ttl: int,
    clock: Clock,
) -> ExpectationEstimateStore:
    return CachedExpectationEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationEstimateQuery:
    """Selects expectation estimates. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationEstimate]) -> list[ExpectationEstimate]:
        matched: list[ExpectationEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_estimates(
    store: ExpectationEstimateStore,
    query: ExpectationEstimateQuery,
) -> list[ExpectationEstimate]:
    return query.apply(store.list())


@dataclass
class ExpectationEstimateView:
    """How screens and exports show a expectation estimate."""

    code: str
    title: str
    sample_rate: str
    score: str
    maximum_text: str
    watermark: str
    status_label: str


def to_expectation_estimate_view(item: ExpectationEstimate) -> ExpectationEstimateView:
    return ExpectationEstimateView(
        code=item.code,
        title=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        score=format(item.score, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_estimate_views(items: list[ExpectationEstimate]) -> list[ExpectationEstimateView]:
    views: list[ExpectationEstimateView] = []
    for item in items:
        views.append(to_expectation_estimate_view(item))
    return views


def sum_expectation_estimate_view(view: ExpectationEstimateView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_score = float(view.score)
    parsed_maximum = float(view.maximum_text)
    return parsed_sample_rate + parsed_score + parsed_maximum


@dataclass
class ExpectationEstimateManager:
    """Moves expectation estimates through their life cycle and keeps a journal of what it did."""

    store: ExpectationEstimateStore
    validator: ExpectationEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationEstimateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationEstimateStatus.WITHDRAWN)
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


def new_expectation_estimate_manager(store: ExpectationEstimateStore, clock: Clock) -> ExpectationEstimateManager:
    return ExpectationEstimateManager(
        store=store,
        validator=default_expectation_estimate_validator(),
        clock=clock,
        journal=[],
    )


def expectation_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_expectation_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
