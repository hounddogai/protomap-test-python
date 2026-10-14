"""Default steward quotas: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.mapping.rolling_glossary_term_exception import (
    RollingGlossaryTermException,
    classify_rolling_glossary_term_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultStewardQuotaStatus(StrEnum):
    """Where a default steward quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultStewardQuota:
    """A default steward quota as the steward team keeps it."""

    code: str
    title: str
    summary: str
    currency: str
    feature_name: str
    reviewer: str
    country: str
    schema_version: int
    cost: float
    limit: int
    priority: int
    status: DefaultStewardQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultStewardQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultStewardQuotaStatus) -> bool:
        match self.status:
            case DefaultStewardQuotaStatus.NEW:
                return next_ == DefaultStewardQuotaStatus.FAILED
            case DefaultStewardQuotaStatus.QUEUED:
                match next_:
                    case DefaultStewardQuotaStatus.RUNNING:
                        return True
                return False
            case DefaultStewardQuotaStatus.RUNNING:
                return next_ == DefaultStewardQuotaStatus.DONE or next_ == DefaultStewardQuotaStatus.FAILED
            case DefaultStewardQuotaStatus.DONE:
                return next_ == DefaultStewardQuotaStatus.FAILED
        return False

    def move_to(self, next_: DefaultStewardQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default steward quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.priority) + float(self.limit), 2)

    def copy(self) -> DefaultStewardQuota:
        return DefaultStewardQuota(
            code=self.code,
            title=self.title,
            summary=self.summary,
            currency=self.currency,
            feature_name=self.feature_name,
            reviewer=self.reviewer,
            country=self.country,
            schema_version=self.schema_version,
            cost=self.cost,
            limit=self.limit,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_steward_quota(code: str, title: str) -> DefaultStewardQuota:
    """Starts a default steward quota in status new."""
    return DefaultStewardQuota(
        code=code,
        title=title,
        summary="",
        currency="",
        feature_name="",
        reviewer="",
        country="",
        schema_version=0,
        cost=0.0,
        limit=0,
        priority=0,
        status=DefaultStewardQuotaStatus.NEW,
    )


class DefaultStewardQuotaRule(Protocol):
    """A rule a default steward quota must pass. Check returns its problems, or none."""

    def check(self, item: DefaultStewardQuota) -> list[str]: ...


@dataclass
class DefaultStewardQuotaCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultStewardQuota) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStewardQuotaRequiredSummaryRule:
    message: str

    def check(self, item: DefaultStewardQuota) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultStewardQuotaRequiredTitleRule:
    message: str

    def check(self, item: DefaultStewardQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultStewardQuotaCodePrefixRule:
    prefix: str

    def check(self, item: DefaultStewardQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultStewardQuotaValidator:
    """Runs every rule of a default steward quota."""

    rules: list[DefaultStewardQuotaRule]

    def validate(self, item: DefaultStewardQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultStewardQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultStewardQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_steward_quota_validator() -> DefaultStewardQuotaValidator:
    return DefaultStewardQuotaValidator(
        rules=[DefaultStewardQuotaCurrencyLengthRule(max_length=255), DefaultStewardQuotaRequiredSummaryRule(message="default steward quota needs this field"), DefaultStewardQuotaRequiredTitleRule(message="default steward quota needs a value"), DefaultStewardQuotaCodePrefixRule(prefix="Q")],
    )


class DefaultStewardQuotaStore(Protocol):
    """Keeps default steward quotas by code."""

    def find(self, code: str) -> DefaultStewardQuota | None: ...

    def save(self, item: DefaultStewardQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultStewardQuota]: ...


@dataclass
class MemoryDefaultStewardQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultStewardQuota]
    order: list[str]

    def find(self, code: str) -> DefaultStewardQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultStewardQuota) -> None:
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

    def list(self) -> list[DefaultStewardQuota]:
        out: list[DefaultStewardQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_steward_quota_store() -> DefaultStewardQuotaStore:
    return MemoryDefaultStewardQuotaStore(items={}, order=[])


@dataclass
class CachedDefaultStewardQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultStewardQuotaStore
    entries: dict[str, DefaultStewardQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultStewardQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultStewardQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultStewardQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultStewardQuota]:
        return self.inner.list()


def new_cached_default_steward_quota_store(
    inner: MemoryDefaultStewardQuotaStore,
    ttl: int,
    clock: Clock,
) -> DefaultStewardQuotaStore:
    return CachedDefaultStewardQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultStewardQuotaQuery:
    """Selects default steward quotas. Empty fields match all."""

    country: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultStewardQuota) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultStewardQuota]) -> list[DefaultStewardQuota]:
        matched: list[DefaultStewardQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_steward_quotas(
    store: DefaultStewardQuotaStore,
    query: DefaultStewardQuotaQuery,
) -> list[DefaultStewardQuota]:
    return query.apply(store.list())


class DefaultStewardQuotaAdjuster(Protocol):
    """One step of the default steward quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultStewardQuota, value: float) -> float: ...


@dataclass
class CountryDefaultStewardQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DefaultStewardQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultStewardQuotaLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: DefaultStewardQuota, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class FlaggedDefaultStewardQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultStewardQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultStewardQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultStewardQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultStewardQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultStewardQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultStewardQuotaEngine:
    """Runs the default steward quota steps in order and keeps a trace of each."""

    steps: list[DefaultStewardQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultStewardQuota) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultStewardQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_steward_quota_engine(flags: Registry) -> DefaultStewardQuotaEngine:
    return DefaultStewardQuotaEngine(
        steps=[CountryDefaultStewardQuotaAdjuster(factors={"central": 1.1, "online": 0.96, "north": 0.84}), DefaultStewardQuotaLimitOffsetAdjuster(weight=1.21), FlaggedDefaultStewardQuotaAdjuster(flags=flags, flag="default-steward-quota-tiered", percent=3.2), PercentDefaultStewardQuotaAdjuster(percent=-15.4), RoundingDefaultStewardQuotaAdjuster(step=5.0)],
        trace=[],
        floor=3.0,
        ceiling=81975.3,
    )


@dataclass
class DefaultStewardQuotaView:
    """How screens and exports show a default steward quota."""

    code_text: str
    title_text: str
    summary_text: str
    currency_text: str
    feature_name: str
    reviewer: str
    country: str
    schema_version_text: str
    cost_text: str
    limit: str
    priority_text: str
    status_label: str


def to_default_steward_quota_view(item: DefaultStewardQuota) -> DefaultStewardQuotaView:
    return DefaultStewardQuotaView(
        code_text=item.code,
        title_text=item.title,
        summary_text=item.summary,
        currency_text=item.currency,
        feature_name=truncate(item.feature_name, 120),
        reviewer=item.reviewer,
        country=item.country,
        schema_version_text=str(item.schema_version),
        cost_text=format(item.cost, ".2f"),
        limit=str(item.limit),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_default_steward_quota_views(items: list[DefaultStewardQuota]) -> list[DefaultStewardQuotaView]:
    views: list[DefaultStewardQuotaView] = []
    for item in items:
        views.append(to_default_steward_quota_view(item))
    return views


def sum_default_steward_quota_view(view: DefaultStewardQuotaView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_cost = float(view.cost_text)
    parsed_limit = int(view.limit)
    return float(parsed_schema_version) + parsed_cost + float(parsed_limit)


@dataclass
class DefaultStewardQuotaManager:
    """Moves default steward quotas through their life cycle and keeps a journal of what it did."""

    store: DefaultStewardQuotaStore
    validator: DefaultStewardQuotaValidator
    clock: Clock
    journal: list[str]
    engine: DefaultStewardQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default steward quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultStewardQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default steward quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultStewardQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default steward quota {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_default_steward_quota_manager(
    store: DefaultStewardQuotaStore,
    clock: Clock,
    flags: Registry,
) -> DefaultStewardQuotaManager:
    return DefaultStewardQuotaManager(
        store=store,
        validator=default_default_steward_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_default_steward_quota_engine(flags),
    )


def default_steward_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_steward_quota(score: float) -> str:
    """Names the band a default steward quota score falls in."""
    if score < 18.6:
        return "ok"
    if score < 24.2:
        return "minimal"
    if score < 55.3:
        return "elevated"
    return "watch"


def default_steward_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62669.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62669.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_glossary_term_exceptions_for_quota(
    items: list[RollingGlossaryTermException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_steward_quotas_from_exception(
    items: list[RollingGlossaryTermException],
) -> list[DefaultStewardQuota]:
    out: list[DefaultStewardQuota] = []
    for item in items:
        derived = new_default_steward_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_default_steward_quota(item: DefaultStewardQuota) -> str:
    return classify_rolling_glossary_term_exception(item.net_value())
