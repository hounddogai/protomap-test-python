"""Consent templates: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_ledger.primary_access_request_preference import (
    PrimaryAccessRequestPreference,
)
from acme_data.domains.governance.access_request.request_ledger.seasonal_access_request_ledger import (
    seasonal_access_request_ledger_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentTemplateStatus(StrEnum):
    """Where a consent template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsentTemplate:
    """A consent template. Its code is unique within a tenant."""

    code: str
    name: str
    label: str
    summary: str
    expires_at: int
    unit: str
    drift: float
    threshold: float
    currency: str
    status: ConsentTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsentTemplateStatus) -> bool:
        match self.status:
            case ConsentTemplateStatus.PROPOSED:
                return next_ == ConsentTemplateStatus.REJECTED
            case ConsentTemplateStatus.APPROVED:
                match next_:
                    case ConsentTemplateStatus.REJECTED | ConsentTemplateStatus.WITHDRAWN:
                        return True
                return False
            case ConsentTemplateStatus.REJECTED:
                return next_ == ConsentTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: ConsentTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.drift * float(self.expires_at), 2)

    def copy(self) -> ConsentTemplate:
        return ConsentTemplate(
            code=self.code,
            name=self.name,
            label=self.label,
            summary=self.summary,
            expires_at=self.expires_at,
            unit=self.unit,
            drift=self.drift,
            threshold=self.threshold,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_consent_template(code: str, name: str) -> ConsentTemplate:
    """Starts a consent template in status proposed."""
    return ConsentTemplate(
        code=code,
        name=name,
        label="",
        summary="",
        expires_at=0,
        unit="",
        drift=0.0,
        threshold=0.0,
        currency="",
        status=ConsentTemplateStatus.PROPOSED,
    )


class ConsentTemplateRule(Protocol):
    """A rule a consent template must pass. Check returns its problems, or none."""

    def check(self, item: ConsentTemplate) -> list[str]: ...


@dataclass
class ConsentTemplateSummaryLengthRule:
    max_length: int

    def check(self, item: ConsentTemplate) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentTemplateCodeLengthRule:
    max_length: int

    def check(self, item: ConsentTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentTemplateDriftRangeRule:
    min: float
    max: float

    def check(self, item: ConsentTemplate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ConsentTemplateThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ConsentTemplate) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ConsentTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ConsentTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentTemplateValidator:
    """Runs every rule of a consent template."""

    rules: list[ConsentTemplateRule]

    def validate(self, item: ConsentTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_template_validator() -> ConsentTemplateValidator:
    return ConsentTemplateValidator(
        rules=[ConsentTemplateSummaryLengthRule(max_length=120), ConsentTemplateCodeLengthRule(max_length=1000), ConsentTemplateDriftRangeRule(min=4.8, max=3091.0), ConsentTemplateThresholdRangeRule(min=6.8, max=3536.9), ConsentTemplateCodePrefixRule(prefix="OPS")],
    )


class ConsentTemplateStore(Protocol):
    """Keeps consent templates by code."""

    def find(self, code: str) -> ConsentTemplate | None: ...

    def save(self, item: ConsentTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentTemplate]: ...


@dataclass
class MemoryConsentTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentTemplate]
    order: list[str]

    def find(self, code: str) -> ConsentTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentTemplate) -> None:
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

    def list(self) -> list[ConsentTemplate]:
        out: list[ConsentTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_template_store() -> ConsentTemplateStore:
    return MemoryConsentTemplateStore(items={}, order=[])


@dataclass
class CachedConsentTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentTemplateStore
    entries: dict[str, ConsentTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentTemplate]:
        return self.inner.list()


def new_cached_consent_template_store(
    inner: MemoryConsentTemplateStore,
    ttl: int,
    clock: Clock,
) -> ConsentTemplateStore:
    return CachedConsentTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentTemplateQuery:
    """Selects consent templates. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentTemplate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentTemplate]) -> list[ConsentTemplate]:
        matched: list[ConsentTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_templates(store: ConsentTemplateStore, query: ConsentTemplateQuery) -> list[ConsentTemplate]:
    return query.apply(store.list())


@dataclass
class ConsentTemplateView:
    """How screens and exports show a consent template."""

    code: str
    name_text: str
    label: str
    summary: str
    expires_at: str
    unit: str
    drift: str
    threshold: str
    currency_text: str
    status_label: str


def to_consent_template_view(item: ConsentTemplate) -> ConsentTemplateView:
    return ConsentTemplateView(
        code=item.code,
        name_text=truncate(item.name, 120),
        label=item.label,
        summary=item.summary,
        expires_at=str(item.expires_at),
        unit=item.unit,
        drift=format(item.drift, ".2f"),
        threshold=format(item.threshold, ".2f"),
        currency_text=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_consent_template_views(items: list[ConsentTemplate]) -> list[ConsentTemplateView]:
    views: list[ConsentTemplateView] = []
    for item in items:
        views.append(to_consent_template_view(item))
    return views


def sum_consent_template_view(view: ConsentTemplateView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_drift = float(view.drift)
    parsed_threshold = float(view.threshold)
    return float(parsed_expires_at) + parsed_drift + parsed_threshold


@dataclass
class ConsentTemplateReport:
    """Totals of consent templates by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_consent_template_report(title: str, items: list[ConsentTemplate], clock: Clock) -> ConsentTemplateReport:
    groups: dict[str, list[ConsentTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return ConsentTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consent_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def consent_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_consent_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_access_request_preferences_for_template(
    items: list[PrimaryAccessRequestPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_consent_templates_from_preference(items: list[PrimaryAccessRequestPreference]) -> list[ConsentTemplate]:
    out: list[ConsentTemplate] = []
    for item in items:
        derived = new_consent_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_consent_template(item: ConsentTemplate) -> str:
    return seasonal_access_request_ledger_bucket(item.adjusted_exposure())
