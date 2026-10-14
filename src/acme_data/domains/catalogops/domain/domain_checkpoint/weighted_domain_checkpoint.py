"""Weighted domain checkpoints: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.manifests.tag_policy_manifest import classify_tag_policy_manifest
from acme_data.domains.catalogops.tag_policy.manifests.tag_policy_template import TagPolicyTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedDomainCheckpointStatus(StrEnum):
    """Where a weighted domain checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedDomainCheckpoint:
    """The record of a weighted domain checkpoint and its current status."""

    code: str
    name: str
    ends_at: int
    version: int
    description: str
    rate: float
    grace_days: int
    freshness_hours: int
    model_id: str
    status: WeightedDomainCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDomainCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedDomainCheckpointStatus) -> bool:
        match self.status:
            case WeightedDomainCheckpointStatus.REQUESTED:
                match next_:
                    case WeightedDomainCheckpointStatus.REVOKED | WeightedDomainCheckpointStatus.EXPIRED:
                        return True
                return False
            case WeightedDomainCheckpointStatus.GRANTED:
                return next_ == WeightedDomainCheckpointStatus.EXPIRED
            case WeightedDomainCheckpointStatus.REVOKED:
                return next_ == WeightedDomainCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedDomainCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted domain checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.version) + self.rate, 2)

    def copy(self) -> WeightedDomainCheckpoint:
        return WeightedDomainCheckpoint(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            version=self.version,
            description=self.description,
            rate=self.rate,
            grace_days=self.grace_days,
            freshness_hours=self.freshness_hours,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_domain_checkpoint(code: str, name: str) -> WeightedDomainCheckpoint:
    """Starts a weighted domain checkpoint in status requested."""
    return WeightedDomainCheckpoint(
        code=code,
        name=name,
        ends_at=0,
        version=0,
        description="",
        rate=0.0,
        grace_days=0,
        freshness_hours=0,
        model_id="",
        status=WeightedDomainCheckpointStatus.REQUESTED,
    )


class WeightedDomainCheckpointRule(Protocol):
    """A rule a weighted domain checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDomainCheckpoint) -> list[str]: ...


@dataclass
class WeightedDomainCheckpointGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDomainCheckpoint) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedDomainCheckpointDescriptionLengthRule:
    max_length: int

    def check(self, item: WeightedDomainCheckpoint) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDomainCheckpointRequiredDescriptionRule:
    message: str

    def check(self, item: WeightedDomainCheckpoint) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDomainCheckpointEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDomainCheckpoint) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class WeightedDomainCheckpointModelIdLengthRule:
    max_length: int

    def check(self, item: WeightedDomainCheckpoint) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDomainCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: WeightedDomainCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedDomainCheckpointValidator:
    """Runs every rule of a weighted domain checkpoint."""

    rules: list[WeightedDomainCheckpointRule]

    def validate(self, item: WeightedDomainCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedDomainCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDomainCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_domain_checkpoint_validator() -> WeightedDomainCheckpointValidator:
    return WeightedDomainCheckpointValidator(
        rules=[WeightedDomainCheckpointGraceDaysRangeRule(min=80, max=3600), WeightedDomainCheckpointDescriptionLengthRule(max_length=80), WeightedDomainCheckpointRequiredDescriptionRule(message="weighted domain checkpoint needs this field"), WeightedDomainCheckpointEndsAtRangeRule(min=80, max=3600), WeightedDomainCheckpointModelIdLengthRule(max_length=255), WeightedDomainCheckpointCodePrefixRule(prefix="REF")],
    )


class WeightedDomainCheckpointStore(Protocol):
    """Keeps weighted domain checkpoints by code."""

    def find(self, code: str) -> WeightedDomainCheckpoint | None: ...

    def save(self, item: WeightedDomainCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDomainCheckpoint]: ...


@dataclass
class MemoryWeightedDomainCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDomainCheckpoint]
    order: list[str]

    def find(self, code: str) -> WeightedDomainCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDomainCheckpoint) -> None:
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

    def list(self) -> list[WeightedDomainCheckpoint]:
        out: list[WeightedDomainCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_domain_checkpoint_store() -> WeightedDomainCheckpointStore:
    return MemoryWeightedDomainCheckpointStore(items={}, order=[])


@dataclass
class CachedWeightedDomainCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDomainCheckpointStore
    entries: dict[str, WeightedDomainCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDomainCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDomainCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDomainCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDomainCheckpoint]:
        return self.inner.list()


def new_cached_weighted_domain_checkpoint_store(
    inner: MemoryWeightedDomainCheckpointStore,
    ttl: int,
    clock: Clock,
) -> WeightedDomainCheckpointStore:
    return CachedWeightedDomainCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDomainCheckpointQuery:
    """Selects weighted domain checkpoints. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDomainCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDomainCheckpoint]) -> list[WeightedDomainCheckpoint]:
        matched: list[WeightedDomainCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_domain_checkpoints(
    store: WeightedDomainCheckpointStore,
    query: WeightedDomainCheckpointQuery,
) -> list[WeightedDomainCheckpoint]:
    return query.apply(store.list())


@dataclass
class WeightedDomainCheckpointReport:
    """Totals of weighted domain checkpoints by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_weighted_domain_checkpoint_report(
    title: str,
    items: list[WeightedDomainCheckpoint],
    clock: Clock,
) -> WeightedDomainCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedDomainCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedDomainCheckpointCoordinator:
    """Moves weighted domain checkpoints through their life cycle and keeps a journal of what it did."""

    store: WeightedDomainCheckpointStore
    validator: WeightedDomainCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted domain checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedDomainCheckpointStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted domain checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedDomainCheckpointStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_weighted_domain_checkpoint_coordinator(
    store: WeightedDomainCheckpointStore,
    clock: Clock,
) -> WeightedDomainCheckpointCoordinator:
    return WeightedDomainCheckpointCoordinator(
        store=store,
        validator=default_weighted_domain_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def merge_weighted_domain_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_domain_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-domain-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tag_policy_templates_for_checkpoint(items: list[TagPolicyTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_weighted_domain_checkpoints_from_template(
    items: list[TagPolicyTemplate],
) -> list[WeightedDomainCheckpoint]:
    out: list[WeightedDomainCheckpoint] = []
    for item in items:
        derived = new_weighted_domain_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_weighted_domain_checkpoint(item: WeightedDomainCheckpoint) -> str:
    return classify_tag_policy_manifest(item.projected_value())
