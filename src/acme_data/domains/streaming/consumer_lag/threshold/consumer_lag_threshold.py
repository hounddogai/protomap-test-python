"""Consumer lag thresholds: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.reservation.replay_quota import ReplayQuota, replay_quota_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ConsumerLagThresholdStatus(StrEnum):
    """Where a consumer lag threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsumerLagThreshold:
    """The record of a consumer lag threshold and its current status."""

    code: str
    name: str
    limit: int
    channel: str
    tags: list[str]
    attempts: int
    sample_rate: float
    external_ref: str
    reviewer: str
    summary: str
    expires_at: int
    status: ConsumerLagThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagThresholdStatus) -> bool:
        match self.status:
            case ConsumerLagThresholdStatus.PROPOSED:
                match next_:
                    case ConsumerLagThresholdStatus.APPROVED | ConsumerLagThresholdStatus.WITHDRAWN:
                        return True
                return False
            case ConsumerLagThresholdStatus.APPROVED:
                return next_ == ConsumerLagThresholdStatus.REJECTED or next_ == ConsumerLagThresholdStatus.WITHDRAWN
            case ConsumerLagThresholdStatus.REJECTED:
                return next_ == ConsumerLagThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: ConsumerLagThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'consumer lag threshold'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.attempts) + float(self.limit), 2)

    def copy(self) -> ConsumerLagThreshold:
        return ConsumerLagThreshold(
            code=self.code,
            name=self.name,
            limit=self.limit,
            channel=self.channel,
            tags=self.tags,
            attempts=self.attempts,
            sample_rate=self.sample_rate,
            external_ref=self.external_ref,
            reviewer=self.reviewer,
            summary=self.summary,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_consumer_lag_threshold(code: str, name: str) -> ConsumerLagThreshold:
    """Starts a consumer lag threshold in status proposed."""
    return ConsumerLagThreshold(
        code=code,
        name=name,
        limit=0,
        channel="",
        tags=[],
        attempts=0,
        sample_rate=0.0,
        external_ref="",
        reviewer="",
        summary="",
        expires_at=0,
        status=ConsumerLagThresholdStatus.PROPOSED,
    )


class ConsumerLagThresholdRule(Protocol):
    """A rule a consumer lag threshold must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagThreshold) -> list[str]: ...


@dataclass
class ConsumerLagThresholdNameLengthRule:
    max_length: int

    def check(self, item: ConsumerLagThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagThresholdRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagThresholdValidator:
    """Runs every rule of a consumer lag threshold."""

    rules: list[ConsumerLagThresholdRule]

    def validate(self, item: ConsumerLagThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_threshold_validator() -> ConsumerLagThresholdValidator:
    return ConsumerLagThresholdValidator(
        rules=[ConsumerLagThresholdNameLengthRule(max_length=16), ConsumerLagThresholdCodeLengthRule(max_length=120), ConsumerLagThresholdRequiredCodeRule(message="consumer lag threshold needs a value")],
    )


class ConsumerLagThresholdStore(Protocol):
    """Keeps consumer lag thresholds by code."""

    def find(self, code: str) -> ConsumerLagThreshold | None: ...

    def save(self, item: ConsumerLagThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagThreshold]: ...


@dataclass
class MemoryConsumerLagThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagThreshold]
    order: list[str]

    def find(self, code: str) -> ConsumerLagThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagThreshold) -> None:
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

    def list(self) -> list[ConsumerLagThreshold]:
        out: list[ConsumerLagThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_threshold_store() -> ConsumerLagThresholdStore:
    return MemoryConsumerLagThresholdStore(items={}, order=[])


@dataclass
class CachedConsumerLagThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagThresholdStore
    entries: dict[str, ConsumerLagThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagThreshold]:
        return self.inner.list()


def new_cached_consumer_lag_threshold_store(
    inner: MemoryConsumerLagThresholdStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagThresholdStore:
    return CachedConsumerLagThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagThresholdQuery:
    """Selects consumer lag thresholds. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagThreshold) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagThreshold]) -> list[ConsumerLagThreshold]:
        matched: list[ConsumerLagThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_thresholds(
    store: ConsumerLagThresholdStore,
    query: ConsumerLagThresholdQuery,
) -> list[ConsumerLagThreshold]:
    return query.apply(store.list())


class ConsumerLagThresholdAdjuster(Protocol):
    """One step of the consumer lag threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagThreshold, value: float) -> float: ...


@dataclass
class CapConsumerLagThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConsumerLagThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingConsumerLagThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentConsumerLagThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelConsumerLagThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ConsumerLagThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagThresholdEngine:
    """Runs the consumer lag threshold steps in order and keeps a trace of each."""

    steps: list[ConsumerLagThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagThreshold) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_threshold_engine() -> ConsumerLagThresholdEngine:
    return ConsumerLagThresholdEngine(
        steps=[CapConsumerLagThresholdAdjuster(cap=4530.0), MinimumConsumerLagThresholdAdjuster(minimum=22.3), RoundingConsumerLagThresholdAdjuster(step=1.0), PercentConsumerLagThresholdAdjuster(percent=-1.0), ChannelConsumerLagThresholdAdjuster(factors={"east": 1.01})],
        trace=[],
        floor=1.9,
        ceiling=77006.8,
    )


@dataclass
class ConsumerLagThresholdView:
    """How screens and exports show a consumer lag threshold."""

    code: str
    name: str
    limit_text: str
    channel_text: str
    attempts: str
    sample_rate: str
    external_ref: str
    reviewer_text: str
    summary: str
    expires_at: str
    status_label: str


def to_consumer_lag_threshold_view(item: ConsumerLagThreshold) -> ConsumerLagThresholdView:
    return ConsumerLagThresholdView(
        code=item.code,
        name=truncate(item.name, 40),
        limit_text=str(item.limit),
        channel_text=truncate(item.channel, 80),
        attempts=str(item.attempts),
        sample_rate=format(item.sample_rate, ".2f"),
        external_ref=truncate(item.external_ref, 80),
        reviewer_text=item.reviewer,
        summary=item.summary,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_threshold_views(items: list[ConsumerLagThreshold]) -> list[ConsumerLagThresholdView]:
    views: list[ConsumerLagThresholdView] = []
    for item in items:
        views.append(to_consumer_lag_threshold_view(item))
    return views


def sum_consumer_lag_threshold_view(view: ConsumerLagThresholdView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_attempts = int(view.attempts)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_limit) + float(parsed_attempts) + parsed_sample_rate


@dataclass
class ConsumerLagThresholdService:
    """Moves consumer lag thresholds through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagThresholdStore
    validator: ConsumerLagThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagThresholdStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagThresholdStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag threshold {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_consumer_lag_threshold_service(
    store: ConsumerLagThresholdStore,
    clock: Clock,
) -> ConsumerLagThresholdService:
    return ConsumerLagThresholdService(
        store=store,
        validator=default_consumer_lag_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_threshold_engine(),
    )


def consumer_lag_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_consumer_lag_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_consumer_lag_threshold_code(code: str) -> str:
    """Puts a consumer lag threshold code in its canonical CLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLT-"):
        return clean
    return f"CLT-{clean.replace(' ', '-')}"


def consumer_lag_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_replay_quotas_for_threshold(items: list[ReplayQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_consumer_lag_thresholds_from_quota(items: list[ReplayQuota]) -> list[ConsumerLagThreshold]:
    out: list[ConsumerLagThreshold] = []
    for item in items:
        derived = new_consumer_lag_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_consumer_lag_threshold(item: ConsumerLagThreshold) -> str:
    return replay_quota_bucket(item.effective_total())
