"""Throttle scores: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleScoreStatus(StrEnum):
    """Where a throttle score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleScore:
    """One throttle score, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    amount: float
    grace_days: int
    source: str
    sample_rate: float
    external_ref: str
    owner_team: str
    status: ThrottleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleScoreStatus) -> bool:
        match self.status:
            case ThrottleScoreStatus.OPEN:
                return next_ == ThrottleScoreStatus.RESOLVED
            case ThrottleScoreStatus.IN_REVIEW:
                match next_:
                    case ThrottleScoreStatus.REOPENED:
                        return True
                return False
            case ThrottleScoreStatus.RESOLVED:
                return next_ == ThrottleScoreStatus.ARCHIVED
            case ThrottleScoreStatus.REOPENED:
                return next_ == ThrottleScoreStatus.ARCHIVED
        return False

    def move_to(self, next_: ThrottleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'throttle score'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(self.amount - float(self.grace_days), 2)

    def copy(self) -> ThrottleScore:
        return ThrottleScore(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            amount=self.amount,
            grace_days=self.grace_days,
            source=self.source,
            sample_rate=self.sample_rate,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_throttle_score(code: str, label: str) -> ThrottleScore:
    """Starts a throttle score in status open."""
    return ThrottleScore(
        code=code,
        label=label,
        attributes={},
        amount=0.0,
        grace_days=0,
        source="",
        sample_rate=0.0,
        external_ref="",
        owner_team="",
        status=ThrottleScoreStatus.OPEN,
    )


class ThrottleScoreRule(Protocol):
    """A rule a throttle score must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleScore) -> list[str]: ...


@dataclass
class ThrottleScoreCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleScoreRequiredCodeRule:
    message: str

    def check(self, item: ThrottleScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleScoreLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleScoreExternalRefLengthRule:
    max_length: int

    def check(self, item: ThrottleScore) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleScoreSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleScore) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ThrottleScoreValidator:
    """Runs every rule of a throttle score."""

    rules: list[ThrottleScoreRule]

    def validate(self, item: ThrottleScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_score_validator() -> ThrottleScoreValidator:
    return ThrottleScoreValidator(
        rules=[ThrottleScoreCodeLengthRule(max_length=32), ThrottleScoreRequiredCodeRule(message="throttle score needs this field"), ThrottleScoreLabelLengthRule(max_length=1000), ThrottleScoreExternalRefLengthRule(max_length=120), ThrottleScoreSampleRateRangeRule(min=9.4, max=4365.1)],
    )


class ThrottleScoreStore(Protocol):
    """Keeps throttle scores by code."""

    def find(self, code: str) -> ThrottleScore | None: ...

    def save(self, item: ThrottleScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleScore]: ...


@dataclass
class MemoryThrottleScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleScore]
    order: list[str]

    def find(self, code: str) -> ThrottleScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleScore) -> None:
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

    def list(self) -> list[ThrottleScore]:
        out: list[ThrottleScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_score_store() -> ThrottleScoreStore:
    return MemoryThrottleScoreStore(items={}, order=[])


@dataclass
class CachedThrottleScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleScoreStore
    entries: dict[str, ThrottleScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleScore]:
        return self.inner.list()


def new_cached_throttle_score_store(inner: MemoryThrottleScoreStore, ttl: int, clock: Clock) -> ThrottleScoreStore:
    return CachedThrottleScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleScoreQuery:
    """Selects throttle scores. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleScore) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleScore]) -> list[ThrottleScore]:
        matched: list[ThrottleScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_scores(store: ThrottleScoreStore, query: ThrottleScoreQuery) -> list[ThrottleScore]:
    return query.apply(store.list())


@dataclass
class ThrottleScoreView:
    """How screens and exports show a throttle score."""

    code: str
    label_text: str
    amount_text: str
    grace_days: str
    source: str
    sample_rate: str
    external_ref: str
    owner_team_text: str
    status_label: str


def to_throttle_score_view(item: ThrottleScore) -> ThrottleScoreView:
    return ThrottleScoreView(
        code=item.code,
        label_text=item.label,
        amount_text=format(item.amount, ".2f"),
        grace_days=str(item.grace_days),
        source=item.source,
        sample_rate=format(item.sample_rate, ".2f"),
        external_ref=item.external_ref,
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_throttle_score_views(items: list[ThrottleScore]) -> list[ThrottleScoreView]:
    views: list[ThrottleScoreView] = []
    for item in items:
        views.append(to_throttle_score_view(item))
    return views


def sum_throttle_score_view(view: ThrottleScoreView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_grace_days = int(view.grace_days)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_amount + float(parsed_grace_days) + parsed_sample_rate


@dataclass
class ThrottleScoreService:
    """Moves throttle scores through their life cycle and keeps a journal of what it did."""

    store: ThrottleScoreStore
    validator: ThrottleScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle score {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleScoreStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleScoreStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_throttle_score_service(store: ThrottleScoreStore, clock: Clock) -> ThrottleScoreService:
    return ThrottleScoreService(store=store, validator=default_throttle_score_validator(), clock=clock, journal=[])


def probe_throttle_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
