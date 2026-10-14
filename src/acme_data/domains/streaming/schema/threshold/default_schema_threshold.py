"""Default schema thresholds: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.milestone.global_partition_plan_milestone import (
    global_partition_plan_milestone_bucket,
)
from acme_data.domains.streaming.partition_plan.milestone.partition_plan_request import PartitionPlanRequest
from acme_data.domains.streaming.replay.override_item.adaptive_replay_draft import adaptive_replay_draft_bucket
from acme_data.domains.streaming.replay.override_item.regional_replay_override import RegionalReplayOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultSchemaThresholdStatus(StrEnum):
    """Where a default schema threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultSchemaThreshold:
    """A default schema threshold. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    bytes_scanned: int
    visible: bool
    notes: str
    version: int
    external_ref: str
    ends_at: int
    attributes: dict[str, str]
    status: DefaultSchemaThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSchemaThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultSchemaThresholdStatus) -> bool:
        match self.status:
            case DefaultSchemaThresholdStatus.IDLE:
                return next_ == DefaultSchemaThresholdStatus.READY or next_ == DefaultSchemaThresholdStatus.DRAINING
            case DefaultSchemaThresholdStatus.WARMING:
                match next_:
                    case DefaultSchemaThresholdStatus.READY:
                        return True
                return False
            case DefaultSchemaThresholdStatus.READY:
                return next_ == DefaultSchemaThresholdStatus.DRAINING or next_ == DefaultSchemaThresholdStatus.STOPPED
            case DefaultSchemaThresholdStatus.DRAINING:
                return next_ == DefaultSchemaThresholdStatus.STOPPED
        return False

    def move_to(self, next_: DefaultSchemaThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schema threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.bytes_scanned) + float(self.watermark), 2)

    def copy(self) -> DefaultSchemaThreshold:
        return DefaultSchemaThreshold(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            visible=self.visible,
            notes=self.notes,
            version=self.version,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_schema_threshold(code: str, title: str) -> DefaultSchemaThreshold:
    """Starts a default schema threshold in status idle."""
    return DefaultSchemaThreshold(
        code=code,
        title=title,
        watermark=0,
        bytes_scanned=0,
        visible=False,
        notes="",
        version=0,
        external_ref="",
        ends_at=0,
        attributes={},
        status=DefaultSchemaThresholdStatus.IDLE,
    )


class DefaultSchemaThresholdRule(Protocol):
    """A rule a default schema threshold must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSchemaThreshold) -> list[str]: ...


@dataclass
class DefaultSchemaThresholdCodeLengthRule:
    max_length: int

    def check(self, item: DefaultSchemaThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSchemaThresholdRequiredTitleRule:
    message: str

    def check(self, item: DefaultSchemaThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSchemaThresholdTitleLengthRule:
    max_length: int

    def check(self, item: DefaultSchemaThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSchemaThresholdValidator:
    """Runs every rule of a default schema threshold."""

    rules: list[DefaultSchemaThresholdRule]

    def validate(self, item: DefaultSchemaThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSchemaThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSchemaThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_schema_threshold_validator() -> DefaultSchemaThresholdValidator:
    return DefaultSchemaThresholdValidator(
        rules=[DefaultSchemaThresholdCodeLengthRule(max_length=80), DefaultSchemaThresholdRequiredTitleRule(message="default schema threshold needs an entry"), DefaultSchemaThresholdTitleLengthRule(max_length=1000)],
    )


class DefaultSchemaThresholdStore(Protocol):
    """Keeps default schema thresholds by code."""

    def find(self, code: str) -> DefaultSchemaThreshold | None: ...

    def save(self, item: DefaultSchemaThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSchemaThreshold]: ...


@dataclass
class MemoryDefaultSchemaThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSchemaThreshold]
    order: list[str]

    def find(self, code: str) -> DefaultSchemaThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSchemaThreshold) -> None:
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

    def list(self) -> list[DefaultSchemaThreshold]:
        out: list[DefaultSchemaThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_schema_threshold_store() -> DefaultSchemaThresholdStore:
    return MemoryDefaultSchemaThresholdStore(items={}, order=[])


@dataclass
class CachedDefaultSchemaThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSchemaThresholdStore
    entries: dict[str, DefaultSchemaThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSchemaThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSchemaThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSchemaThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSchemaThreshold]:
        return self.inner.list()


def new_cached_default_schema_threshold_store(
    inner: MemoryDefaultSchemaThresholdStore,
    ttl: int,
    clock: Clock,
) -> DefaultSchemaThresholdStore:
    return CachedDefaultSchemaThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSchemaThresholdQuery:
    """Selects default schema thresholds. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSchemaThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSchemaThreshold]) -> list[DefaultSchemaThreshold]:
        matched: list[DefaultSchemaThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_schema_thresholds(
    store: DefaultSchemaThresholdStore,
    query: DefaultSchemaThresholdQuery,
) -> list[DefaultSchemaThreshold]:
    return query.apply(store.list())


@dataclass
class DefaultSchemaThresholdView:
    """How screens and exports show a default schema threshold."""

    code: str
    title_text: str
    watermark: str
    bytes_scanned_text: str
    visible: str
    notes_text: str
    version: str
    external_ref: str
    ends_at_text: str
    status_label: str


def to_default_schema_threshold_view(item: DefaultSchemaThreshold) -> DefaultSchemaThresholdView:
    return DefaultSchemaThresholdView(
        code=item.code,
        title_text=truncate(item.title, 64),
        watermark=str(item.watermark),
        bytes_scanned_text=str(item.bytes_scanned),
        visible=f"{item.visible}",
        notes_text=truncate(item.notes, 64),
        version=str(item.version),
        external_ref=truncate(item.external_ref, 40),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_schema_threshold_views(items: list[DefaultSchemaThreshold]) -> list[DefaultSchemaThresholdView]:
    views: list[DefaultSchemaThresholdView] = []
    for item in items:
        views.append(to_default_schema_threshold_view(item))
    return views


def sum_default_schema_threshold_view(view: DefaultSchemaThresholdView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_version = int(view.version)
    return float(parsed_watermark) + float(parsed_bytes_scanned) + float(parsed_version)


@dataclass
class DefaultSchemaThresholdCoordinator:
    """Moves default schema thresholds through their life cycle and keeps a journal of what it did."""

    store: DefaultSchemaThresholdStore
    validator: DefaultSchemaThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSchemaThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSchemaThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_schema_threshold_coordinator(
    store: DefaultSchemaThresholdStore,
    clock: Clock,
) -> DefaultSchemaThresholdCoordinator:
    return DefaultSchemaThresholdCoordinator(
        store=store,
        validator=default_default_schema_threshold_validator(),
        clock=clock,
        journal=[],
    )


def normalize_default_schema_threshold_code(code: str) -> str:
    """Puts a default schema threshold code in its canonical DST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DST-"):
        return clean
    return f"DST-{clean.replace(' ', '-')}"


def probe_default_schema_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-schema-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_schema_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_schema_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_regional_replay_overrides_for_threshold(items: list[RegionalReplayOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_schema_thresholds_from_override(
    items: list[RegionalReplayOverride],
) -> list[DefaultSchemaThreshold]:
    out: list[DefaultSchemaThreshold] = []
    for item in items:
        derived = new_default_schema_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_default_schema_threshold(item: DefaultSchemaThreshold) -> str:
    return adaptive_replay_draft_bucket(item.net_exposure())


def summarize_partition_plan_requests_for_threshold(items: list[PartitionPlanRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_default_schema_thresholds_from_request(
    items: list[PartitionPlanRequest],
) -> list[DefaultSchemaThreshold]:
    out: list[DefaultSchemaThreshold] = []
    for item in items:
        derived = new_default_schema_threshold(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_default_schema_threshold(item: DefaultSchemaThreshold) -> str:
    return global_partition_plan_milestone_bucket(item.net_exposure())
