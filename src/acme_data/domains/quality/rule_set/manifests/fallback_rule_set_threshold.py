"""Fallback rule set thresholds: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackRuleSetThresholdStatus(StrEnum):
    """Where a fallback rule set threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackRuleSetThreshold:
    """One fallback rule set threshold, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    floor_value: float
    attributes: dict[str, str]
    checksum: str
    status: FallbackRuleSetThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRuleSetThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackRuleSetThresholdStatus) -> bool:
        match self.status:
            case FallbackRuleSetThresholdStatus.PLANNED:
                match next_:
                    case FallbackRuleSetThresholdStatus.IN_PROGRESS | FallbackRuleSetThresholdStatus.COMPLETED:
                        return True
                return False
            case FallbackRuleSetThresholdStatus.SCHEDULED:
                return next_ == FallbackRuleSetThresholdStatus.IN_PROGRESS or next_ == FallbackRuleSetThresholdStatus.CANCELLED
            case FallbackRuleSetThresholdStatus.IN_PROGRESS:
                return next_ == FallbackRuleSetThresholdStatus.COMPLETED or next_ == FallbackRuleSetThresholdStatus.CANCELLED
            case FallbackRuleSetThresholdStatus.COMPLETED:
                match next_:
                    case FallbackRuleSetThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRuleSetThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rule set threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.attempts) - self.floor_value, 2)

    def copy(self) -> FallbackRuleSetThreshold:
        return FallbackRuleSetThreshold(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            floor_value=self.floor_value,
            attributes=self.attributes,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_rule_set_threshold(code: str, label: str) -> FallbackRuleSetThreshold:
    """Starts a fallback rule set threshold in status planned."""
    return FallbackRuleSetThreshold(
        code=code,
        label=label,
        attempts=0,
        floor_value=0.0,
        attributes={},
        checksum="",
        status=FallbackRuleSetThresholdStatus.PLANNED,
    )


class FallbackRuleSetThresholdRule(Protocol):
    """A rule a fallback rule set threshold must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRuleSetThreshold) -> list[str]: ...


@dataclass
class FallbackRuleSetThresholdRequiredLabelRule:
    message: str

    def check(self, item: FallbackRuleSetThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRuleSetThresholdCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRuleSetThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRuleSetThresholdCodeLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetThresholdLabelLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackRuleSetThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class FallbackRuleSetThresholdValidator:
    """Runs every rule of a fallback rule set threshold."""

    rules: list[FallbackRuleSetThresholdRule]

    def validate(self, item: FallbackRuleSetThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackRuleSetThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRuleSetThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rule_set_threshold_validator() -> FallbackRuleSetThresholdValidator:
    return FallbackRuleSetThresholdValidator(
        rules=[FallbackRuleSetThresholdRequiredLabelRule(message="fallback rule set threshold needs a value"), FallbackRuleSetThresholdCodePrefixRule(prefix="OPS"), FallbackRuleSetThresholdCodeLengthRule(max_length=255), FallbackRuleSetThresholdLabelLengthRule(max_length=86400), FallbackRuleSetThresholdAllowedCodeRule(allowed=["primary"])],
    )


class FallbackRuleSetThresholdStore(Protocol):
    """Keeps fallback rule set thresholds by code."""

    def find(self, code: str) -> FallbackRuleSetThreshold | None: ...

    def save(self, item: FallbackRuleSetThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRuleSetThreshold]: ...


@dataclass
class MemoryFallbackRuleSetThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRuleSetThreshold]
    order: list[str]

    def find(self, code: str) -> FallbackRuleSetThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRuleSetThreshold) -> None:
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

    def list(self) -> list[FallbackRuleSetThreshold]:
        out: list[FallbackRuleSetThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rule_set_threshold_store() -> FallbackRuleSetThresholdStore:
    return MemoryFallbackRuleSetThresholdStore(items={}, order=[])


@dataclass
class CachedFallbackRuleSetThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRuleSetThresholdStore
    entries: dict[str, FallbackRuleSetThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRuleSetThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRuleSetThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRuleSetThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRuleSetThreshold]:
        return self.inner.list()


def new_cached_fallback_rule_set_threshold_store(
    inner: MemoryFallbackRuleSetThresholdStore,
    ttl: int,
    clock: Clock,
) -> FallbackRuleSetThresholdStore:
    return CachedFallbackRuleSetThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRuleSetThresholdQuery:
    """Selects fallback rule set thresholds. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRuleSetThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRuleSetThreshold]) -> list[FallbackRuleSetThreshold]:
        matched: list[FallbackRuleSetThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rule_set_thresholds(
    store: FallbackRuleSetThresholdStore,
    query: FallbackRuleSetThresholdQuery,
) -> list[FallbackRuleSetThreshold]:
    return query.apply(store.list())


@dataclass
class FallbackRuleSetThresholdView:
    """How screens and exports show a fallback rule set threshold."""

    code_text: str
    label_text: str
    attempts: str
    floor_value: str
    checksum: str
    status_label: str


def to_fallback_rule_set_threshold_view(item: FallbackRuleSetThreshold) -> FallbackRuleSetThresholdView:
    return FallbackRuleSetThresholdView(
        code_text=truncate(item.code, 40),
        label_text=item.label,
        attempts=str(item.attempts),
        floor_value=format(item.floor_value, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_rule_set_threshold_views(
    items: list[FallbackRuleSetThreshold],
) -> list[FallbackRuleSetThresholdView]:
    views: list[FallbackRuleSetThresholdView] = []
    for item in items:
        views.append(to_fallback_rule_set_threshold_view(item))
    return views


def sum_fallback_rule_set_threshold_view(view: FallbackRuleSetThresholdView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_attempts) + parsed_floor_value


def probe_fallback_rule_set_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-rule-set-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_rule_set_threshold(score: float) -> str:
    """Names the band a fallback rule set threshold score falls in."""
    if score < 15.1:
        return "medium"
    if score < 77.1:
        return "low"
    return "high"


def normalize_fallback_rule_set_threshold_code(code: str) -> str:
    """Puts a fallback rule set threshold code in its canonical FRST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRST-"):
        return clean
    return f"FRST-{clean.replace(' ', '-')}"


def merge_fallback_rule_set_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
