"""Scheduled steward quotas: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.milestone.regional_classification_policy import (
    classify_regional_classification_policy,
)
from acme_data.domains.catalogops.classification.milestone.strict_classification_milestone import (
    StrictClassificationMilestone,
)
from acme_data.domains.catalogops.glossary_term.manifests.scheduled_glossary_term_override import (
    classify_scheduled_glossary_term_override,
)
from acme_data.domains.catalogops.glossary_term.manifests.strict_glossary_term_quota import StrictGlossaryTermQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledStewardQuotaStatus(StrEnum):
    """Where a scheduled steward quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledStewardQuota:
    """The record of a scheduled steward quota and its current status."""

    code: str
    title: str
    ceiling: float
    minimum: float
    limit: int
    label: str
    status: ScheduledStewardQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStewardQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStewardQuotaStatus) -> bool:
        match self.status:
            case ScheduledStewardQuotaStatus.IDLE:
                match next_:
                    case ScheduledStewardQuotaStatus.READY | ScheduledStewardQuotaStatus.DRAINING:
                        return True
                return False
            case ScheduledStewardQuotaStatus.WARMING:
                match next_:
                    case ScheduledStewardQuotaStatus.STOPPED:
                        return True
                return False
            case ScheduledStewardQuotaStatus.READY:
                match next_:
                    case ScheduledStewardQuotaStatus.DRAINING | ScheduledStewardQuotaStatus.STOPPED:
                        return True
                return False
            case ScheduledStewardQuotaStatus.DRAINING:
                match next_:
                    case ScheduledStewardQuotaStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledStewardQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled steward quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled steward quota'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.limit) * self.minimum, 2)

    def copy(self) -> ScheduledStewardQuota:
        return ScheduledStewardQuota(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            minimum=self.minimum,
            limit=self.limit,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_steward_quota(code: str, title: str) -> ScheduledStewardQuota:
    """Starts a scheduled steward quota in status idle."""
    return ScheduledStewardQuota(
        code=code,
        title=title,
        ceiling=0.0,
        minimum=0.0,
        limit=0,
        label="",
        status=ScheduledStewardQuotaStatus.IDLE,
    )


class ScheduledStewardQuotaRule(Protocol):
    """A rule a scheduled steward quota must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledStewardQuota) -> list[str]: ...


@dataclass
class ScheduledStewardQuotaMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledStewardQuota) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ScheduledStewardQuotaCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledStewardQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledStewardQuotaRequiredTitleRule:
    message: str

    def check(self, item: ScheduledStewardQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStewardQuotaTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledStewardQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStewardQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledStewardQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class ScheduledStewardQuotaCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledStewardQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStewardQuotaValidator:
    """Runs every rule of a scheduled steward quota."""

    rules: list[ScheduledStewardQuotaRule]

    def validate(self, item: ScheduledStewardQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledStewardQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledStewardQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_steward_quota_validator() -> ScheduledStewardQuotaValidator:
    return ScheduledStewardQuotaValidator(
        rules=[ScheduledStewardQuotaMinimumRangeRule(min=1.1, max=2376.0), ScheduledStewardQuotaCodePrefixRule(prefix="Q"), ScheduledStewardQuotaRequiredTitleRule(message="scheduled steward quota needs a value"), ScheduledStewardQuotaTitleLengthRule(max_length=3600), ScheduledStewardQuotaAllowedLabelRule(allowed=["global", "batched"]), ScheduledStewardQuotaCodeLengthRule(max_length=120)],
    )


class ScheduledStewardQuotaStore(Protocol):
    """Keeps scheduled steward quotas by code."""

    def find(self, code: str) -> ScheduledStewardQuota | None: ...

    def save(self, item: ScheduledStewardQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledStewardQuota]: ...


@dataclass
class MemoryScheduledStewardQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledStewardQuota]
    order: list[str]

    def find(self, code: str) -> ScheduledStewardQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledStewardQuota) -> None:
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

    def list(self) -> list[ScheduledStewardQuota]:
        out: list[ScheduledStewardQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_steward_quota_store() -> ScheduledStewardQuotaStore:
    return MemoryScheduledStewardQuotaStore(items={}, order=[])


@dataclass
class CachedScheduledStewardQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledStewardQuotaStore
    entries: dict[str, ScheduledStewardQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledStewardQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledStewardQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledStewardQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledStewardQuota]:
        return self.inner.list()


def new_cached_scheduled_steward_quota_store(
    inner: MemoryScheduledStewardQuotaStore,
    ttl: int,
    clock: Clock,
) -> ScheduledStewardQuotaStore:
    return CachedScheduledStewardQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledStewardQuotaQuery:
    """Selects scheduled steward quotas. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledStewardQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledStewardQuota]) -> list[ScheduledStewardQuota]:
        matched: list[ScheduledStewardQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_steward_quotas(
    store: ScheduledStewardQuotaStore,
    query: ScheduledStewardQuotaQuery,
) -> list[ScheduledStewardQuota]:
    return query.apply(store.list())


@dataclass
class ScheduledStewardQuotaReport:
    """Totals of scheduled steward quotas by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_steward_quota_report(
    title: str,
    items: list[ScheduledStewardQuota],
    clock: Clock,
) -> ScheduledStewardQuotaReport:
    groups: dict[str, list[ScheduledStewardQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledStewardQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ScheduledStewardQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledStewardQuotaCoordinator:
    """Moves scheduled steward quotas through their life cycle and keeps a journal of what it did."""

    store: ScheduledStewardQuotaStore
    validator: ScheduledStewardQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled steward quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledStewardQuotaStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled steward quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledStewardQuotaStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_scheduled_steward_quota_coordinator(
    store: ScheduledStewardQuotaStore,
    clock: Clock,
) -> ScheduledStewardQuotaCoordinator:
    return ScheduledStewardQuotaCoordinator(
        store=store,
        validator=default_scheduled_steward_quota_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_steward_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def scheduled_steward_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_glossary_term_quotas_for_quota(items: list[StrictGlossaryTermQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_scheduled_steward_quotas_from_quota(items: list[StrictGlossaryTermQuota]) -> list[ScheduledStewardQuota]:
    out: list[ScheduledStewardQuota] = []
    for item in items:
        derived = new_scheduled_steward_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_scheduled_steward_quota(item: ScheduledStewardQuota) -> str:
    return classify_scheduled_glossary_term_override(item.projected_volume())


def summarize_strict_classification_milestones_for_quota(
    items: list[StrictClassificationMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_scheduled_steward_quotas_from_milestone(
    items: list[StrictClassificationMilestone],
) -> list[ScheduledStewardQuota]:
    out: list[ScheduledStewardQuota] = []
    for item in items:
        derived = new_scheduled_steward_quota(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_scheduled_steward_quota(item: ScheduledStewardQuota) -> str:
    return classify_regional_classification_policy(item.projected_volume())
