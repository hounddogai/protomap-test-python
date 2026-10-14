"""Default topic thresholds: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultTopicThresholdStatus(StrEnum):
    """Where a default topic threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultTopicThreshold:
    """The record of a default topic threshold and its current status."""

    code: str
    label: str
    summary: str
    description: str
    tags: list[str]
    window_days: int
    status: DefaultTopicThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTopicThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultTopicThresholdStatus) -> bool:
        match self.status:
            case DefaultTopicThresholdStatus.REQUESTED:
                match next_:
                    case DefaultTopicThresholdStatus.EXPIRED:
                        return True
                return False
            case DefaultTopicThresholdStatus.GRANTED:
                match next_:
                    case DefaultTopicThresholdStatus.REVOKED:
                        return True
                return False
            case DefaultTopicThresholdStatus.REVOKED:
                match next_:
                    case DefaultTopicThresholdStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultTopicThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default topic threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> DefaultTopicThreshold:
        return DefaultTopicThreshold(
            code=self.code,
            label=self.label,
            summary=self.summary,
            description=self.description,
            tags=self.tags,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_topic_threshold(code: str, label: str) -> DefaultTopicThreshold:
    """Starts a default topic threshold in status requested."""
    return DefaultTopicThreshold(
        code=code,
        label=label,
        summary="",
        description="",
        tags=[],
        window_days=0,
        status=DefaultTopicThresholdStatus.REQUESTED,
    )


class DefaultTopicThresholdRule(Protocol):
    """A rule a default topic threshold must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTopicThreshold) -> list[str]: ...


@dataclass
class DefaultTopicThresholdWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultTopicThreshold) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DefaultTopicThresholdDescriptionLengthRule:
    max_length: int

    def check(self, item: DefaultTopicThreshold) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTopicThresholdCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTopicThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTopicThresholdRequiredDescriptionRule:
    message: str

    def check(self, item: DefaultTopicThreshold) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTopicThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultTopicThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class DefaultTopicThresholdValidator:
    """Runs every rule of a default topic threshold."""

    rules: list[DefaultTopicThresholdRule]

    def validate(self, item: DefaultTopicThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTopicThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTopicThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_topic_threshold_validator() -> DefaultTopicThresholdValidator:
    return DefaultTopicThresholdValidator(
        rules=[DefaultTopicThresholdWindowDaysRangeRule(min=255, max=255), DefaultTopicThresholdDescriptionLengthRule(max_length=32), DefaultTopicThresholdCodePrefixRule(prefix="REF"), DefaultTopicThresholdRequiredDescriptionRule(message="default topic threshold needs this field"), DefaultTopicThresholdAllowedCodeRule(allowed=["weighted", "lenient", "primary"])],
    )


class DefaultTopicThresholdStore(Protocol):
    """Keeps default topic thresholds by code."""

    def find(self, code: str) -> DefaultTopicThreshold | None: ...

    def save(self, item: DefaultTopicThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTopicThreshold]: ...


@dataclass
class MemoryDefaultTopicThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTopicThreshold]
    order: list[str]

    def find(self, code: str) -> DefaultTopicThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTopicThreshold) -> None:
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

    def list(self) -> list[DefaultTopicThreshold]:
        out: list[DefaultTopicThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_topic_threshold_store() -> DefaultTopicThresholdStore:
    return MemoryDefaultTopicThresholdStore(items={}, order=[])


@dataclass
class CachedDefaultTopicThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTopicThresholdStore
    entries: dict[str, DefaultTopicThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTopicThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTopicThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTopicThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTopicThreshold]:
        return self.inner.list()


def new_cached_default_topic_threshold_store(
    inner: MemoryDefaultTopicThresholdStore,
    ttl: int,
    clock: Clock,
) -> DefaultTopicThresholdStore:
    return CachedDefaultTopicThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTopicThresholdQuery:
    """Selects default topic thresholds. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTopicThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTopicThreshold]) -> list[DefaultTopicThreshold]:
        matched: list[DefaultTopicThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_topic_thresholds(
    store: DefaultTopicThresholdStore,
    query: DefaultTopicThresholdQuery,
) -> list[DefaultTopicThreshold]:
    return query.apply(store.list())


@dataclass
class DefaultTopicThresholdView:
    """How screens and exports show a default topic threshold."""

    code: str
    label: str
    summary: str
    description: str
    window_days: str
    status_label: str


def to_default_topic_threshold_view(item: DefaultTopicThreshold) -> DefaultTopicThresholdView:
    return DefaultTopicThresholdView(
        code=item.code,
        label=item.label,
        summary=item.summary,
        description=item.description,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_default_topic_threshold_views(items: list[DefaultTopicThreshold]) -> list[DefaultTopicThresholdView]:
    views: list[DefaultTopicThresholdView] = []
    for item in items:
        views.append(to_default_topic_threshold_view(item))
    return views


def sum_default_topic_threshold_view(view: DefaultTopicThresholdView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class DefaultTopicThresholdCoordinator:
    """Moves default topic thresholds through their life cycle and keeps a journal of what it did."""

    store: DefaultTopicThresholdStore
    validator: DefaultTopicThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default topic threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTopicThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default topic threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTopicThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_default_topic_threshold_coordinator(
    store: DefaultTopicThresholdStore,
    clock: Clock,
) -> DefaultTopicThresholdCoordinator:
    return DefaultTopicThresholdCoordinator(
        store=store,
        validator=default_default_topic_threshold_validator(),
        clock=clock,
        journal=[],
    )


def default_topic_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 376.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 376.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_default_topic_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_topic_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_default_topic_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-topic-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
