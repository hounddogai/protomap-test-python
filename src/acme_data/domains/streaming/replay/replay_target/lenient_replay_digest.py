"""Lenient replay digests: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.profile.pending_consumer_lag_profile import (
    normalize_pending_consumer_lag_profile_code,
)
from acme_data.domains.streaming.consumer_lag.profile.strict_consumer_lag_claim import StrictConsumerLagClaim
from acme_data.domains.streaming.topic.audit.legacy_topic_proposal import LegacyTopicProposal
from acme_data.domains.streaming.topic.audit.topic_audit import topic_audit_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LenientReplayDigestStatus(StrEnum):
    """Where a lenient replay digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientReplayDigest:
    """A lenient replay digest. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    country: str
    archived: bool
    owner_team: str
    currency: str
    external_ref: str
    category: str
    threshold: float
    feature_name: str
    status: LenientReplayDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientReplayDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientReplayDigestStatus) -> bool:
        match self.status:
            case LenientReplayDigestStatus.NEW:
                match next_:
                    case LenientReplayDigestStatus.QUEUED | LenientReplayDigestStatus.RUNNING:
                        return True
                return False
            case LenientReplayDigestStatus.QUEUED:
                match next_:
                    case LenientReplayDigestStatus.RUNNING | LenientReplayDigestStatus.FAILED:
                        return True
                return False
            case LenientReplayDigestStatus.RUNNING:
                return next_ == LenientReplayDigestStatus.FAILED
            case LenientReplayDigestStatus.DONE:
                match next_:
                    case LenientReplayDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientReplayDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient replay digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> LenientReplayDigest:
        return LenientReplayDigest(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            country=self.country,
            archived=self.archived,
            owner_team=self.owner_team,
            currency=self.currency,
            external_ref=self.external_ref,
            category=self.category,
            threshold=self.threshold,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_replay_digest(code: str, title: str) -> LenientReplayDigest:
    """Starts a lenient replay digest in status new."""
    return LenientReplayDigest(
        code=code,
        title=title,
        contact_email="",
        country="",
        archived=False,
        owner_team="",
        currency="",
        external_ref="",
        category="",
        threshold=0.0,
        feature_name="",
        status=LenientReplayDigestStatus.NEW,
    )


class LenientReplayDigestRule(Protocol):
    """A rule a lenient replay digest must pass. Check returns its problems, or none."""

    def check(self, item: LenientReplayDigest) -> list[str]: ...


@dataclass
class LenientReplayDigestArchivedGuardRule:
    limit: float

    def check(self, item: LenientReplayDigest) -> list[str]:
        if item.archived and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while archived"]
        return []


@dataclass
class LenientReplayDigestRequiredTitleRule:
    message: str

    def check(self, item: LenientReplayDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientReplayDigestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: LenientReplayDigest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class LenientReplayDigestValidator:
    """Runs every rule of a lenient replay digest."""

    rules: list[LenientReplayDigestRule]

    def validate(self, item: LenientReplayDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientReplayDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientReplayDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_replay_digest_validator() -> LenientReplayDigestValidator:
    return LenientReplayDigestValidator(
        rules=[LenientReplayDigestArchivedGuardRule(limit=4.1), LenientReplayDigestRequiredTitleRule(message="lenient replay digest needs this field"), LenientReplayDigestThresholdRangeRule(min=8.4, max=2890.5)],
    )


class LenientReplayDigestStore(Protocol):
    """Keeps lenient replay digests by code."""

    def find(self, code: str) -> LenientReplayDigest | None: ...

    def save(self, item: LenientReplayDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientReplayDigest]: ...


@dataclass
class MemoryLenientReplayDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientReplayDigest]
    order: list[str]

    def find(self, code: str) -> LenientReplayDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientReplayDigest) -> None:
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

    def list(self) -> list[LenientReplayDigest]:
        out: list[LenientReplayDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_replay_digest_store() -> LenientReplayDigestStore:
    return MemoryLenientReplayDigestStore(items={}, order=[])


@dataclass
class CachedLenientReplayDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientReplayDigestStore
    entries: dict[str, LenientReplayDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientReplayDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientReplayDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientReplayDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientReplayDigest]:
        return self.inner.list()


def new_cached_lenient_replay_digest_store(
    inner: MemoryLenientReplayDigestStore,
    ttl: int,
    clock: Clock,
) -> LenientReplayDigestStore:
    return CachedLenientReplayDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientReplayDigestQuery:
    """Selects lenient replay digests. Empty fields match all."""

    country: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientReplayDigest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientReplayDigest]) -> list[LenientReplayDigest]:
        matched: list[LenientReplayDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_replay_digests(
    store: LenientReplayDigestStore,
    query: LenientReplayDigestQuery,
) -> list[LenientReplayDigest]:
    return query.apply(store.list())


class LenientReplayDigestStep(Protocol):
    """One step of the lenient replay digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientReplayDigest, value: float) -> float: ...


@dataclass
class CapLenientReplayDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientReplayDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientReplayDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientReplayDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientReplayDigestThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: LenientReplayDigest, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RoundingLenientReplayDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientReplayDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLenientReplayDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientReplayDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientReplayDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientReplayDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientReplayDigestEngine:
    """Runs the lenient replay digest steps in order and keeps a trace of each."""

    steps: list[LenientReplayDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientReplayDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientReplayDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_replay_digest_engine(flags: Registry) -> LenientReplayDigestEngine:
    return LenientReplayDigestEngine(
        steps=[CapLenientReplayDigestAdjuster(cap=8554.0), TieredLenientReplayDigestAdjuster(bounds=[6149.0, 7544.0, 8890.0], rates=[1.13, 1.12, 1.16]), LenientReplayDigestThresholdOffsetAdjuster(weight=1.18), RoundingLenientReplayDigestAdjuster(step=0.5), FlaggedLenientReplayDigestAdjuster(flags=flags, flag="lenient-replay-digest-capped", percent=-6.4), PercentLenientReplayDigestAdjuster(percent=22.2)],
        trace=[],
        floor=0.5,
        ceiling=52649.6,
    )


@dataclass
class LenientReplayDigestManager:
    """Moves lenient replay digests through their life cycle and keeps a journal of what it did."""

    store: LenientReplayDigestStore
    validator: LenientReplayDigestValidator
    clock: Clock
    journal: list[str]
    engine: LenientReplayDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient replay digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientReplayDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient replay digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientReplayDigestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient replay digest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_lenient_replay_digest_manager(
    store: LenientReplayDigestStore,
    clock: Clock,
    flags: Registry,
) -> LenientReplayDigestManager:
    return LenientReplayDigestManager(
        store=store,
        validator=default_lenient_replay_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_replay_digest_engine(flags),
    )


def lenient_replay_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def lenient_replay_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_replay_digest(score: float) -> str:
    """Names the band a lenient replay digest score falls in."""
    if score < 31.4:
        return "ok"
    if score < 32.4:
        return "low"
    if score < 43.3:
        return "watch"
    if score < 57.8:
        return "critical"
    return "minimal"


def summarize_strict_consumer_lag_claims_for_digest(items: list[StrictConsumerLagClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_lenient_replay_digests_from_claim(items: list[StrictConsumerLagClaim]) -> list[LenientReplayDigest]:
    out: list[LenientReplayDigest] = []
    for item in items:
        derived = new_lenient_replay_digest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_lenient_replay_digest(item: LenientReplayDigest) -> str:
    return normalize_pending_consumer_lag_profile_code(item.code)


def summarize_legacy_topic_proposals_for_digest(items: list[LegacyTopicProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_lenient_replay_digests_from_proposal(items: list[LegacyTopicProposal]) -> list[LenientReplayDigest]:
    out: list[LenientReplayDigest] = []
    for item in items:
        derived = new_lenient_replay_digest(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_lenient_replay_digest(item: LenientReplayDigest) -> float:
    return topic_audit_weight(5, True)
