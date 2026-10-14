"""Feature view audits: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.group.deployment_summary import (
    DeploymentSummary,
    normalize_deployment_summary_code,
)
from acme_data.domains.mlops.evaluation.mapping.evaluation_audit import (
    EvaluationAudit,
    normalize_evaluation_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FeatureViewAuditStatus(StrEnum):
    """Where a feature view audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FeatureViewAudit:
    """A feature view audit as the feature view team keeps it."""

    code: str
    title: str
    country: str
    category: str
    job_id: str
    retries: int
    source: str
    partition: str
    attempts: int
    status: FeatureViewAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewAuditStatus) -> bool:
        match self.status:
            case FeatureViewAuditStatus.DRAFT:
                match next_:
                    case FeatureViewAuditStatus.ACTIVE | FeatureViewAuditStatus.SUSPENDED:
                        return True
                return False
            case FeatureViewAuditStatus.PENDING:
                return next_ == FeatureViewAuditStatus.SUSPENDED
            case FeatureViewAuditStatus.ACTIVE:
                match next_:
                    case FeatureViewAuditStatus.SUSPENDED:
                        return True
                return False
            case FeatureViewAuditStatus.SUSPENDED:
                match next_:
                    case FeatureViewAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'feature view audit'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.attempts) + float(self.retries), 2)

    def copy(self) -> FeatureViewAudit:
        return FeatureViewAudit(
            code=self.code,
            title=self.title,
            country=self.country,
            category=self.category,
            job_id=self.job_id,
            retries=self.retries,
            source=self.source,
            partition=self.partition,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_feature_view_audit(code: str, title: str) -> FeatureViewAudit:
    """Starts a feature view audit in status draft."""
    return FeatureViewAudit(
        code=code,
        title=title,
        country="",
        category="",
        job_id="",
        retries=0,
        source="",
        partition="",
        attempts=0,
        status=FeatureViewAuditStatus.DRAFT,
    )


class FeatureViewAuditRule(Protocol):
    """A rule a feature view audit must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewAudit) -> list[str]: ...


@dataclass
class FeatureViewAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewAudit) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewAuditTitleLengthRule:
    max_length: int

    def check(self, item: FeatureViewAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewAuditCountryLengthRule:
    max_length: int

    def check(self, item: FeatureViewAudit) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewAuditValidator:
    """Runs every rule of a feature view audit."""

    rules: list[FeatureViewAuditRule]

    def validate(self, item: FeatureViewAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_audit_validator() -> FeatureViewAuditValidator:
    return FeatureViewAuditValidator(
        rules=[FeatureViewAuditRetriesRangeRule(min=64, max=86400), FeatureViewAuditTitleLengthRule(max_length=3600), FeatureViewAuditCountryLengthRule(max_length=255)],
    )


class FeatureViewAuditStore(Protocol):
    """Keeps feature view audits by code."""

    def find(self, code: str) -> FeatureViewAudit | None: ...

    def save(self, item: FeatureViewAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewAudit]: ...


@dataclass
class MemoryFeatureViewAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewAudit]
    order: list[str]

    def find(self, code: str) -> FeatureViewAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewAudit) -> None:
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

    def list(self) -> list[FeatureViewAudit]:
        out: list[FeatureViewAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_audit_store() -> FeatureViewAuditStore:
    return MemoryFeatureViewAuditStore(items={}, order=[])


@dataclass
class CachedFeatureViewAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewAuditStore
    entries: dict[str, FeatureViewAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewAudit]:
        return self.inner.list()


def new_cached_feature_view_audit_store(
    inner: MemoryFeatureViewAuditStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewAuditStore:
    return CachedFeatureViewAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewAuditQuery:
    """Selects feature view audits. Empty fields match all."""

    country: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewAudit]) -> list[FeatureViewAudit]:
        matched: list[FeatureViewAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_audits(store: FeatureViewAuditStore, query: FeatureViewAuditQuery) -> list[FeatureViewAudit]:
    return query.apply(store.list())


class FeatureViewAuditFactor(Protocol):
    """One step of the feature view audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewAudit, value: float) -> float: ...


@dataclass
class FeatureViewAuditRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: FeatureViewAudit, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedFeatureViewAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFeatureViewAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFeatureViewAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFeatureViewAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryFeatureViewAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: FeatureViewAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FeatureViewAuditEngine:
    """Runs the feature view audit steps in order and keeps a trace of each."""

    steps: list[FeatureViewAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_audit_engine(flags: Registry) -> FeatureViewAuditEngine:
    return FeatureViewAuditEngine(
        steps=[FeatureViewAuditRetriesOffsetAdjuster(weight=0.31), FlaggedFeatureViewAuditAdjuster(flags=flags, flag="feature-view-audit-primary", percent=-1.6), RoundingFeatureViewAuditAdjuster(step=0.5), MinimumFeatureViewAuditAdjuster(minimum=0.2), CapFeatureViewAuditAdjuster(cap=19502.0), CountryFeatureViewAuditAdjuster(factors={"online": 1.36, "west": 0.75})],
        trace=[],
        floor=2.9,
        ceiling=68292.4,
    )


@dataclass
class FeatureViewAuditView:
    """How screens and exports show a feature view audit."""

    code: str
    title: str
    country: str
    category_text: str
    job_id_text: str
    retries: str
    source: str
    partition: str
    attempts_text: str
    status_label: str


def to_feature_view_audit_view(item: FeatureViewAudit) -> FeatureViewAuditView:
    return FeatureViewAuditView(
        code=item.code,
        title=item.title,
        country=truncate(item.country, 120),
        category_text=item.category,
        job_id_text=item.job_id,
        retries=str(item.retries),
        source=item.source,
        partition=item.partition,
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_audit_views(items: list[FeatureViewAudit]) -> list[FeatureViewAuditView]:
    views: list[FeatureViewAuditView] = []
    for item in items:
        views.append(to_feature_view_audit_view(item))
    return views


def sum_feature_view_audit_view(view: FeatureViewAuditView) -> float:
    parsed_retries = int(view.retries)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_retries) + float(parsed_attempts)


@dataclass
class FeatureViewAuditService:
    """Moves feature view audits through their life cycle and keeps a journal of what it did."""

    store: FeatureViewAuditStore
    validator: FeatureViewAuditValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_feature_view_audit_service(
    store: FeatureViewAuditStore,
    clock: Clock,
    flags: Registry,
) -> FeatureViewAuditService:
    return FeatureViewAuditService(
        store=store,
        validator=default_feature_view_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_audit_engine(flags),
    )


def feature_view_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58843.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58843.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_feature_view_audit(score: float) -> str:
    """Names the band a feature view audit score falls in."""
    if score < 31.4:
        return "medium"
    if score < 39.2:
        return "minimal"
    return "low"


def summarize_evaluation_audits_for_audit(items: list[EvaluationAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_feature_view_audits_from_audit(items: list[EvaluationAudit]) -> list[FeatureViewAudit]:
    out: list[FeatureViewAudit] = []
    for item in items:
        derived = new_feature_view_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_feature_view_audit(item: FeatureViewAudit) -> str:
    return normalize_evaluation_audit_code(item.code)


def summarize_deployment_summaries_for_audit(items: list[DeploymentSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_feature_view_audits_from_summary(items: list[DeploymentSummary]) -> list[FeatureViewAudit]:
    out: list[FeatureViewAudit] = []
    for item in items:
        derived = new_feature_view_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_feature_view_audit(item: FeatureViewAudit) -> str:
    return normalize_deployment_summary_code(item.code)
