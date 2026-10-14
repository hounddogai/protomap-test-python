"""Replay reviews: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ReplayReviewStatus(StrEnum):
    """Where a replay review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ReplayReview:
    """One replay review, with what the planners need to act on it."""

    code: str
    label: str
    expires_at: int
    grace_days: int
    threshold: float
    contact_email: str
    owner_team: str
    attributes: dict[str, str]
    discount: float
    status: ReplayReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayReviewStatus) -> bool:
        match self.status:
            case ReplayReviewStatus.CREATED:
                match next_:
                    case ReplayReviewStatus.RETIRED:
                        return True
                return False
            case ReplayReviewStatus.VALIDATED:
                match next_:
                    case ReplayReviewStatus.PUBLISHED | ReplayReviewStatus.RETIRED:
                        return True
                return False
            case ReplayReviewStatus.PUBLISHED:
                return next_ == ReplayReviewStatus.RETIRED
        return False

    def move_to(self, next_: ReplayReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(self.threshold + self.discount, 2)

    def copy(self) -> ReplayReview:
        return ReplayReview(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            grace_days=self.grace_days,
            threshold=self.threshold,
            contact_email=self.contact_email,
            owner_team=self.owner_team,
            attributes=self.attributes,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_replay_review(code: str, label: str) -> ReplayReview:
    """Starts a replay review in status created."""
    return ReplayReview(
        code=code,
        label=label,
        expires_at=0,
        grace_days=0,
        threshold=0.0,
        contact_email="",
        owner_team="",
        attributes={},
        discount=0.0,
        status=ReplayReviewStatus.CREATED,
    )


class ReplayReviewRule(Protocol):
    """A rule a replay review must pass. Check returns its problems, or none."""

    def check(self, item: ReplayReview) -> list[str]: ...


@dataclass
class ReplayReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ReplayReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ReplayReviewContactEmailLengthRule:
    max_length: int

    def check(self, item: ReplayReview) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayReviewRequiredLabelRule:
    message: str

    def check(self, item: ReplayReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayReviewRequiredOwnerTeamRule:
    message: str

    def check(self, item: ReplayReview) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayReviewRequiredCodeRule:
    message: str

    def check(self, item: ReplayReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayReviewValidator:
    """Runs every rule of a replay review."""

    rules: list[ReplayReviewRule]

    def validate(self, item: ReplayReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_review_validator() -> ReplayReviewValidator:
    return ReplayReviewValidator(
        rules=[ReplayReviewAllowedCodeRule(allowed=["primary", "seasonal"]), ReplayReviewContactEmailLengthRule(max_length=120), ReplayReviewRequiredLabelRule(message="replay review needs a value"), ReplayReviewRequiredOwnerTeamRule(message="replay review needs this field"), ReplayReviewRequiredCodeRule(message="replay review needs this field")],
    )


class ReplayReviewStore(Protocol):
    """Keeps replay reviews by code."""

    def find(self, code: str) -> ReplayReview | None: ...

    def save(self, item: ReplayReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayReview]: ...


@dataclass
class MemoryReplayReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayReview]
    order: list[str]

    def find(self, code: str) -> ReplayReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayReview) -> None:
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

    def list(self) -> list[ReplayReview]:
        out: list[ReplayReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_review_store() -> ReplayReviewStore:
    return MemoryReplayReviewStore(items={}, order=[])


@dataclass
class CachedReplayReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayReviewStore
    entries: dict[str, ReplayReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayReview]:
        return self.inner.list()


def new_cached_replay_review_store(inner: MemoryReplayReviewStore, ttl: int, clock: Clock) -> ReplayReviewStore:
    return CachedReplayReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayReviewQuery:
    """Selects replay reviews. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayReview) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayReview]) -> list[ReplayReview]:
        matched: list[ReplayReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_reviews(store: ReplayReviewStore, query: ReplayReviewQuery) -> list[ReplayReview]:
    return query.apply(store.list())


class ReplayReviewFactor(Protocol):
    """One step of the replay review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayReview, value: float) -> float: ...


@dataclass
class ReplayReviewExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ReplayReview, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class OwnerTeamReplayReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ReplayReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingReplayReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplayReviewEngine:
    """Runs the replay review steps in order and keeps a trace of each."""

    steps: list[ReplayReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayReview) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_review_engine() -> ReplayReviewEngine:
    return ReplayReviewEngine(
        steps=[ReplayReviewExpiresAtOffsetAdjuster(weight=0.89), OwnerTeamReplayReviewAdjuster(factors={"east": 1.18, "online": 0.93}), RoundingReplayReviewAdjuster(step=5.0)],
        trace=[],
        floor=3.3,
        ceiling=38083.5,
    )


@dataclass
class ReplayReviewView:
    """How screens and exports show a replay review."""

    code_text: str
    label: str
    expires_at: str
    grace_days_text: str
    threshold: str
    contact_email: str
    owner_team: str
    discount: str
    status_label: str


def to_replay_review_view(item: ReplayReview) -> ReplayReviewView:
    return ReplayReviewView(
        code_text=item.code,
        label=truncate(item.label, 64),
        expires_at=str(item.expires_at),
        grace_days_text=str(item.grace_days),
        threshold=format(item.threshold, ".2f"),
        contact_email=truncate(item.contact_email, 40),
        owner_team=item.owner_team,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_replay_review_views(items: list[ReplayReview]) -> list[ReplayReviewView]:
    views: list[ReplayReviewView] = []
    for item in items:
        views.append(to_replay_review_view(item))
    return views


def sum_replay_review_view(view: ReplayReviewView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_grace_days = int(view.grace_days_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_expires_at) + float(parsed_grace_days) + parsed_threshold


@dataclass
class ReplayReviewCoordinator:
    """Moves replay reviews through their life cycle and keeps a journal of what it did."""

    store: ReplayReviewStore
    validator: ReplayReviewValidator
    clock: Clock
    journal: list[str]
    engine: ReplayReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay review {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayReviewStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay review {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_replay_review_coordinator(store: ReplayReviewStore, clock: Clock) -> ReplayReviewCoordinator:
    return ReplayReviewCoordinator(
        store=store,
        validator=default_replay_review_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_review_engine(),
    )


def normalize_replay_review_code(code: str) -> str:
    """Puts a replay review code in its canonical RR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RR-"):
        return clean
    return f"RR-{clean.replace(' ', '-')}"


def replay_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
