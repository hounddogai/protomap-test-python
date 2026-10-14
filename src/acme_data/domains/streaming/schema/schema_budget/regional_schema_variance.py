"""Regional schema variances: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.baseline.schema_summary import SchemaSummary, schema_summary_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalSchemaVarianceStatus(StrEnum):
    """Where a regional schema variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalSchemaVariance:
    """One regional schema variance, with what the planners need to act on it."""

    code: str
    label: str
    source: str
    phone: str
    maximum: float
    contact_email: str
    name: str
    column: str
    expires_at: int
    row_count: int
    job_id: str
    status: RegionalSchemaVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSchemaVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalSchemaVarianceStatus) -> bool:
        match self.status:
            case RegionalSchemaVarianceStatus.CREATED:
                return next_ == RegionalSchemaVarianceStatus.RETIRED
            case RegionalSchemaVarianceStatus.VALIDATED:
                return next_ == RegionalSchemaVarianceStatus.PUBLISHED or next_ == RegionalSchemaVarianceStatus.RETIRED
            case RegionalSchemaVarianceStatus.PUBLISHED:
                return next_ == RegionalSchemaVarianceStatus.RETIRED
        return False

    def move_to(self, next_: RegionalSchemaVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional schema variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional schema variance'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.expires_at) + self.maximum, 2)

    def copy(self) -> RegionalSchemaVariance:
        return RegionalSchemaVariance(
            code=self.code,
            label=self.label,
            source=self.source,
            phone=self.phone,
            maximum=self.maximum,
            contact_email=self.contact_email,
            name=self.name,
            column=self.column,
            expires_at=self.expires_at,
            row_count=self.row_count,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_schema_variance(code: str, label: str) -> RegionalSchemaVariance:
    """Starts a regional schema variance in status created."""
    return RegionalSchemaVariance(
        code=code,
        label=label,
        source="",
        phone="",
        maximum=0.0,
        contact_email="",
        name="",
        column="",
        expires_at=0,
        row_count=0,
        job_id="",
        status=RegionalSchemaVarianceStatus.CREATED,
    )


class RegionalSchemaVarianceRule(Protocol):
    """A rule a regional schema variance must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSchemaVariance) -> list[str]: ...


@dataclass
class RegionalSchemaVarianceMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalSchemaVariance) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RegionalSchemaVarianceAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalSchemaVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class RegionalSchemaVarianceCodePrefixRule:
    prefix: str

    def check(self, item: RegionalSchemaVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalSchemaVarianceCodeLengthRule:
    max_length: int

    def check(self, item: RegionalSchemaVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSchemaVarianceExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalSchemaVariance) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalSchemaVarianceRequiredPhoneRule:
    message: str

    def check(self, item: RegionalSchemaVariance) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalSchemaVarianceValidator:
    """Runs every rule of a regional schema variance."""

    rules: list[RegionalSchemaVarianceRule]

    def validate(self, item: RegionalSchemaVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalSchemaVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSchemaVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_schema_variance_validator() -> RegionalSchemaVarianceValidator:
    return RegionalSchemaVarianceValidator(
        rules=[RegionalSchemaVarianceMaximumRangeRule(min=1.1, max=3577.3), RegionalSchemaVarianceAllowedNameRule(allowed=["adaptive", "rolling", "lenient"]), RegionalSchemaVarianceCodePrefixRule(prefix="Q"), RegionalSchemaVarianceCodeLengthRule(max_length=86400), RegionalSchemaVarianceExpiresAtRangeRule(min=64, max=80), RegionalSchemaVarianceRequiredPhoneRule(message="regional schema variance needs this field")],
    )


class RegionalSchemaVarianceStore(Protocol):
    """Keeps regional schema variances by code."""

    def find(self, code: str) -> RegionalSchemaVariance | None: ...

    def save(self, item: RegionalSchemaVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSchemaVariance]: ...


@dataclass
class MemoryRegionalSchemaVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSchemaVariance]
    order: list[str]

    def find(self, code: str) -> RegionalSchemaVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSchemaVariance) -> None:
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

    def list(self) -> list[RegionalSchemaVariance]:
        out: list[RegionalSchemaVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_schema_variance_store() -> RegionalSchemaVarianceStore:
    return MemoryRegionalSchemaVarianceStore(items={}, order=[])


@dataclass
class CachedRegionalSchemaVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSchemaVarianceStore
    entries: dict[str, RegionalSchemaVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSchemaVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSchemaVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSchemaVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSchemaVariance]:
        return self.inner.list()


def new_cached_regional_schema_variance_store(
    inner: MemoryRegionalSchemaVarianceStore,
    ttl: int,
    clock: Clock,
) -> RegionalSchemaVarianceStore:
    return CachedRegionalSchemaVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSchemaVarianceQuery:
    """Selects regional schema variances. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSchemaVariance) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSchemaVariance]) -> list[RegionalSchemaVariance]:
        matched: list[RegionalSchemaVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_schema_variances(
    store: RegionalSchemaVarianceStore,
    query: RegionalSchemaVarianceQuery,
) -> list[RegionalSchemaVariance]:
    return query.apply(store.list())


@dataclass
class RegionalSchemaVarianceView:
    """How screens and exports show a regional schema variance."""

    code: str
    label_text: str
    source_text: str
    phone_text: str
    maximum: str
    contact_email: str
    name: str
    column_text: str
    expires_at: str
    row_count: str
    job_id_text: str
    status_label: str


def to_regional_schema_variance_view(item: RegionalSchemaVariance) -> RegionalSchemaVarianceView:
    return RegionalSchemaVarianceView(
        code=truncate(item.code, 40),
        label_text=item.label,
        source_text=item.source,
        phone_text=truncate(item.phone, 80),
        maximum=format(item.maximum, ".2f"),
        contact_email=item.contact_email,
        name=item.name,
        column_text=item.column,
        expires_at=str(item.expires_at),
        row_count=str(item.row_count),
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_schema_variance_views(items: list[RegionalSchemaVariance]) -> list[RegionalSchemaVarianceView]:
    views: list[RegionalSchemaVarianceView] = []
    for item in items:
        views.append(to_regional_schema_variance_view(item))
    return views


def sum_regional_schema_variance_view(view: RegionalSchemaVarianceView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_expires_at = int(view.expires_at)
    parsed_row_count = int(view.row_count)
    return parsed_maximum + float(parsed_expires_at) + float(parsed_row_count)


def regional_schema_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def regional_schema_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_regional_schema_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-schema-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_schema_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_schema_summaries_for_variance(items: list[SchemaSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_regional_schema_variances_from_summary(items: list[SchemaSummary]) -> list[RegionalSchemaVariance]:
    out: list[RegionalSchemaVariance] = []
    for item in items:
        derived = new_regional_schema_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_regional_schema_variance(item: RegionalSchemaVariance) -> float:
    return schema_summary_weight(8, True)
