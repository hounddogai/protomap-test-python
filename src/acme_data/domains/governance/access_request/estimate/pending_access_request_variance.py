"""Pending access request variances: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.forecast.consent_audit import consent_audit_bucket
from acme_data.domains.governance.consent.forecast.regional_consent_forecast import RegionalConsentForecast
from acme_data.domains.governance.retention.forecast.retention_forecast import RetentionForecast
from acme_data.domains.governance.retention.forecast.retention_mapping import normalize_retention_mapping_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingAccessRequestVarianceStatus(StrEnum):
    """Where a pending access request variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingAccessRequestVariance:
    """A pending access request variance. Its code is unique within a tenant."""

    code: str
    label: str
    locale: str
    null_ratio: float
    budget: float
    ceiling: float
    schema_version: int
    title: str
    phone: str
    sequence: int
    notes: str
    status: PendingAccessRequestVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAccessRequestVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingAccessRequestVarianceStatus) -> bool:
        match self.status:
            case PendingAccessRequestVarianceStatus.CREATED:
                return next_ == PendingAccessRequestVarianceStatus.VALIDATED
            case PendingAccessRequestVarianceStatus.VALIDATED:
                match next_:
                    case PendingAccessRequestVarianceStatus.RETIRED:
                        return True
                return False
            case PendingAccessRequestVarianceStatus.PUBLISHED:
                match next_:
                    case PendingAccessRequestVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAccessRequestVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending access request variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.budget + self.ceiling, 2)

    def copy(self) -> PendingAccessRequestVariance:
        return PendingAccessRequestVariance(
            code=self.code,
            label=self.label,
            locale=self.locale,
            null_ratio=self.null_ratio,
            budget=self.budget,
            ceiling=self.ceiling,
            schema_version=self.schema_version,
            title=self.title,
            phone=self.phone,
            sequence=self.sequence,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_access_request_variance(code: str, label: str) -> PendingAccessRequestVariance:
    """Starts a pending access request variance in status created."""
    return PendingAccessRequestVariance(
        code=code,
        label=label,
        locale="",
        null_ratio=0.0,
        budget=0.0,
        ceiling=0.0,
        schema_version=0,
        title="",
        phone="",
        sequence=0,
        notes="",
        status=PendingAccessRequestVarianceStatus.CREATED,
    )


class PendingAccessRequestVarianceRule(Protocol):
    """A rule a pending access request variance must pass. Check returns its problems, or none."""

    def check(self, item: PendingAccessRequestVariance) -> list[str]: ...


@dataclass
class PendingAccessRequestVarianceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingAccessRequestVariance) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingAccessRequestVarianceRequiredLocaleRule:
    message: str

    def check(self, item: PendingAccessRequestVariance) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAccessRequestVarianceRequiredCodeRule:
    message: str

    def check(self, item: PendingAccessRequestVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAccessRequestVarianceCodePrefixRule:
    prefix: str

    def check(self, item: PendingAccessRequestVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingAccessRequestVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingAccessRequestVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class PendingAccessRequestVarianceTitleLengthRule:
    max_length: int

    def check(self, item: PendingAccessRequestVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAccessRequestVarianceValidator:
    """Runs every rule of a pending access request variance."""

    rules: list[PendingAccessRequestVarianceRule]

    def validate(self, item: PendingAccessRequestVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingAccessRequestVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAccessRequestVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_access_request_variance_validator() -> PendingAccessRequestVarianceValidator:
    return PendingAccessRequestVarianceValidator(
        rules=[PendingAccessRequestVarianceNullRatioRangeRule(min=9.7, max=4187.3), PendingAccessRequestVarianceRequiredLocaleRule(message="pending access request variance needs this field"), PendingAccessRequestVarianceRequiredCodeRule(message="pending access request variance needs an entry"), PendingAccessRequestVarianceCodePrefixRule(prefix="OPS"), PendingAccessRequestVarianceAllowedCodeRule(allowed=[]), PendingAccessRequestVarianceTitleLengthRule(max_length=3600)],
    )


class PendingAccessRequestVarianceStore(Protocol):
    """Keeps pending access request variances by code."""

    def find(self, code: str) -> PendingAccessRequestVariance | None: ...

    def save(self, item: PendingAccessRequestVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAccessRequestVariance]: ...


@dataclass
class MemoryPendingAccessRequestVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAccessRequestVariance]
    order: list[str]

    def find(self, code: str) -> PendingAccessRequestVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAccessRequestVariance) -> None:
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

    def list(self) -> list[PendingAccessRequestVariance]:
        out: list[PendingAccessRequestVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_access_request_variance_store() -> PendingAccessRequestVarianceStore:
    return MemoryPendingAccessRequestVarianceStore(items={}, order=[])


@dataclass
class CachedPendingAccessRequestVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAccessRequestVarianceStore
    entries: dict[str, PendingAccessRequestVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAccessRequestVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAccessRequestVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAccessRequestVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAccessRequestVariance]:
        return self.inner.list()


def new_cached_pending_access_request_variance_store(
    inner: MemoryPendingAccessRequestVarianceStore,
    ttl: int,
    clock: Clock,
) -> PendingAccessRequestVarianceStore:
    return CachedPendingAccessRequestVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAccessRequestVarianceQuery:
    """Selects pending access request variances. Empty fields match all."""

    locale: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAccessRequestVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAccessRequestVariance]) -> list[PendingAccessRequestVariance]:
        matched: list[PendingAccessRequestVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_access_request_variances(
    store: PendingAccessRequestVarianceStore,
    query: PendingAccessRequestVarianceQuery,
) -> list[PendingAccessRequestVariance]:
    return query.apply(store.list())


@dataclass
class PendingAccessRequestVarianceReport:
    """Totals of pending access request variances by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_pending_access_request_variance_report(
    title: str,
    items: list[PendingAccessRequestVariance],
    clock: Clock,
) -> PendingAccessRequestVarianceReport:
    groups: dict[str, list[PendingAccessRequestVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingAccessRequestVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return PendingAccessRequestVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingAccessRequestVarianceCoordinator:
    """Moves pending access request variances through their life cycle and keeps a journal of what it did."""

    store: PendingAccessRequestVarianceStore
    validator: PendingAccessRequestVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending access request variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingAccessRequestVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending access request variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingAccessRequestVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_pending_access_request_variance_coordinator(
    store: PendingAccessRequestVarianceStore,
    clock: Clock,
) -> PendingAccessRequestVarianceCoordinator:
    return PendingAccessRequestVarianceCoordinator(
        store=store,
        validator=default_pending_access_request_variance_validator(),
        clock=clock,
        journal=[],
    )


def pending_access_request_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_access_request_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-access-request-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_retention_forecasts_for_variance(items: list[RetentionForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_pending_access_request_variances_from_forecast(
    items: list[RetentionForecast],
) -> list[PendingAccessRequestVariance]:
    out: list[PendingAccessRequestVariance] = []
    for item in items:
        derived = new_pending_access_request_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_pending_access_request_variance(item: PendingAccessRequestVariance) -> str:
    return normalize_retention_mapping_code(item.code)


def summarize_regional_consent_forecasts_for_variance(items: list[RegionalConsentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_pending_access_request_variances_from_forecast_extra(
    items: list[RegionalConsentForecast],
) -> list[PendingAccessRequestVariance]:
    out: list[PendingAccessRequestVariance] = []
    for item in items:
        derived = new_pending_access_request_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_pending_access_request_variance_extra(item: PendingAccessRequestVariance) -> str:
    return consent_audit_bucket(item.projected_volume())
