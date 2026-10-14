"""Regional parameter audits: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalParameterAuditStatus(StrEnum):
    """Where a regional parameter audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalParameterAudit:
    """A regional parameter audit as the parameter team keeps it."""

    code: str
    label: str
    channel: str
    freshness_hours: int
    archived: bool
    reviewer: str
    checksum: str
    status: RegionalParameterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterAuditStatus) -> bool:
        match self.status:
            case RegionalParameterAuditStatus.CREATED:
                return next_ == RegionalParameterAuditStatus.PUBLISHED
            case RegionalParameterAuditStatus.VALIDATED:
                return next_ == RegionalParameterAuditStatus.RETIRED
            case RegionalParameterAuditStatus.PUBLISHED:
                match next_:
                    case RegionalParameterAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalParameterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> RegionalParameterAudit:
        return RegionalParameterAudit(
            code=self.code,
            label=self.label,
            channel=self.channel,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            reviewer=self.reviewer,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_parameter_audit(code: str, label: str) -> RegionalParameterAudit:
    """Starts a regional parameter audit in status created."""
    return RegionalParameterAudit(
        code=code,
        label=label,
        channel="",
        freshness_hours=0,
        archived=False,
        reviewer="",
        checksum="",
        status=RegionalParameterAuditStatus.CREATED,
    )


class RegionalParameterAuditRule(Protocol):
    """A rule a regional parameter audit must pass. Check returns its problems, or none."""

    def check(self, item: RegionalParameterAudit) -> list[str]: ...


@dataclass
class RegionalParameterAuditLabelLengthRule:
    max_length: int

    def check(self, item: RegionalParameterAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterAuditChannelLengthRule:
    max_length: int

    def check(self, item: RegionalParameterAudit) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterAuditFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RegionalParameterAudit) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class RegionalParameterAuditRequiredLabelRule:
    message: str

    def check(self, item: RegionalParameterAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterAuditValidator:
    """Runs every rule of a regional parameter audit."""

    rules: list[RegionalParameterAuditRule]

    def validate(self, item: RegionalParameterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalParameterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalParameterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_parameter_audit_validator() -> RegionalParameterAuditValidator:
    return RegionalParameterAuditValidator(
        rules=[RegionalParameterAuditLabelLengthRule(max_length=3600), RegionalParameterAuditChannelLengthRule(max_length=3600), RegionalParameterAuditFreshnessHoursRangeRule(min=80, max=255), RegionalParameterAuditRequiredLabelRule(message="regional parameter audit needs an entry")],
    )


class RegionalParameterAuditStore(Protocol):
    """Keeps regional parameter audits by code."""

    def find(self, code: str) -> RegionalParameterAudit | None: ...

    def save(self, item: RegionalParameterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalParameterAudit]: ...


@dataclass
class MemoryRegionalParameterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalParameterAudit]
    order: list[str]

    def find(self, code: str) -> RegionalParameterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalParameterAudit) -> None:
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

    def list(self) -> list[RegionalParameterAudit]:
        out: list[RegionalParameterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_parameter_audit_store() -> RegionalParameterAuditStore:
    return MemoryRegionalParameterAuditStore(items={}, order=[])


@dataclass
class CachedRegionalParameterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalParameterAuditStore
    entries: dict[str, RegionalParameterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalParameterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalParameterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalParameterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalParameterAudit]:
        return self.inner.list()


def new_cached_regional_parameter_audit_store(
    inner: MemoryRegionalParameterAuditStore,
    ttl: int,
    clock: Clock,
) -> RegionalParameterAuditStore:
    return CachedRegionalParameterAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalParameterAuditQuery:
    """Selects regional parameter audits. Empty fields match all."""

    channel: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalParameterAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalParameterAudit]) -> list[RegionalParameterAudit]:
        matched: list[RegionalParameterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_parameter_audits(
    store: RegionalParameterAuditStore,
    query: RegionalParameterAuditQuery,
) -> list[RegionalParameterAudit]:
    return query.apply(store.list())


@dataclass
class RegionalParameterAuditView:
    """How screens and exports show a regional parameter audit."""

    code: str
    label_text: str
    channel: str
    freshness_hours: str
    archived: str
    reviewer_text: str
    checksum: str
    status_label: str


def to_regional_parameter_audit_view(item: RegionalParameterAudit) -> RegionalParameterAuditView:
    return RegionalParameterAuditView(
        code=truncate(item.code, 40),
        label_text=item.label,
        channel=item.channel,
        freshness_hours=str(item.freshness_hours),
        archived=f"{item.archived}",
        reviewer_text=item.reviewer,
        checksum=truncate(item.checksum, 80),
        status_label=f"{item.status}".upper(),
    )


def to_regional_parameter_audit_views(items: list[RegionalParameterAudit]) -> list[RegionalParameterAuditView]:
    views: list[RegionalParameterAuditView] = []
    for item in items:
        views.append(to_regional_parameter_audit_view(item))
    return views


def sum_regional_parameter_audit_view(view: RegionalParameterAuditView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_freshness_hours)


def merge_regional_parameter_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_parameter_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-parameter-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
