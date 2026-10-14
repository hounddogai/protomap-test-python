"""Seasonal profile quotas: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_audit.lenient_quarantine_batch import (
    lenient_quarantine_batch_bucket,
)
from acme_data.domains.quality.quarantine.quarantine_audit.quarantine_summary import QuarantineSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalProfileQuotaStatus(StrEnum):
    """Where a seasonal profile quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalProfileQuota:
    """One seasonal profile quota, with what the planners need to act on it."""

    code: str
    label: str
    accuracy: float
    title: str
    contact_email: str
    channel: str
    maximum: float
    duration_minutes: int
    margin: float
    summary: str
    attributes: dict[str, str]
    status: SeasonalProfileQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalProfileQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalProfileQuotaStatus) -> bool:
        match self.status:
            case SeasonalProfileQuotaStatus.DRAFT:
                match next_:
                    case SeasonalProfileQuotaStatus.PENDING:
                        return True
                return False
            case SeasonalProfileQuotaStatus.PENDING:
                return next_ == SeasonalProfileQuotaStatus.SUSPENDED or next_ == SeasonalProfileQuotaStatus.CLOSED
            case SeasonalProfileQuotaStatus.ACTIVE:
                return next_ == SeasonalProfileQuotaStatus.CLOSED
            case SeasonalProfileQuotaStatus.SUSPENDED:
                return next_ == SeasonalProfileQuotaStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalProfileQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal profile quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(self.maximum * self.margin, 2)

    def copy(self) -> SeasonalProfileQuota:
        return SeasonalProfileQuota(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            title=self.title,
            contact_email=self.contact_email,
            channel=self.channel,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            margin=self.margin,
            summary=self.summary,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_profile_quota(code: str, label: str) -> SeasonalProfileQuota:
    """Starts a seasonal profile quota in status draft."""
    return SeasonalProfileQuota(
        code=code,
        label=label,
        accuracy=0.0,
        title="",
        contact_email="",
        channel="",
        maximum=0.0,
        duration_minutes=0,
        margin=0.0,
        summary="",
        attributes={},
        status=SeasonalProfileQuotaStatus.DRAFT,
    )


class SeasonalProfileQuotaRule(Protocol):
    """A rule a seasonal profile quota must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalProfileQuota) -> list[str]: ...


@dataclass
class SeasonalProfileQuotaRequiredLabelRule:
    message: str

    def check(self, item: SeasonalProfileQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalProfileQuotaRequiredCodeRule:
    message: str

    def check(self, item: SeasonalProfileQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalProfileQuotaMarginRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalProfileQuota) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class SeasonalProfileQuotaMaximumRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalProfileQuota) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalProfileQuotaRequiredContactEmailRule:
    message: str

    def check(self, item: SeasonalProfileQuota) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalProfileQuotaLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalProfileQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalProfileQuotaValidator:
    """Runs every rule of a seasonal profile quota."""

    rules: list[SeasonalProfileQuotaRule]

    def validate(self, item: SeasonalProfileQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalProfileQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalProfileQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_profile_quota_validator() -> SeasonalProfileQuotaValidator:
    return SeasonalProfileQuotaValidator(
        rules=[SeasonalProfileQuotaRequiredLabelRule(message="seasonal profile quota needs an entry"), SeasonalProfileQuotaRequiredCodeRule(message="seasonal profile quota needs a value"), SeasonalProfileQuotaMarginRangeRule(min=4.4, max=4936.7), SeasonalProfileQuotaMaximumRangeRule(min=1.5, max=3711.0), SeasonalProfileQuotaRequiredContactEmailRule(message="seasonal profile quota needs an entry"), SeasonalProfileQuotaLabelLengthRule(max_length=3600)],
    )


class SeasonalProfileQuotaStore(Protocol):
    """Keeps seasonal profile quotas by code."""

    def find(self, code: str) -> SeasonalProfileQuota | None: ...

    def save(self, item: SeasonalProfileQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalProfileQuota]: ...


@dataclass
class MemorySeasonalProfileQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalProfileQuota]
    order: list[str]

    def find(self, code: str) -> SeasonalProfileQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalProfileQuota) -> None:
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

    def list(self) -> list[SeasonalProfileQuota]:
        out: list[SeasonalProfileQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_profile_quota_store() -> SeasonalProfileQuotaStore:
    return MemorySeasonalProfileQuotaStore(items={}, order=[])


@dataclass
class CachedSeasonalProfileQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalProfileQuotaStore
    entries: dict[str, SeasonalProfileQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalProfileQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalProfileQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalProfileQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalProfileQuota]:
        return self.inner.list()


def new_cached_seasonal_profile_quota_store(
    inner: MemorySeasonalProfileQuotaStore,
    ttl: int,
    clock: Clock,
) -> SeasonalProfileQuotaStore:
    return CachedSeasonalProfileQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalProfileQuotaQuery:
    """Selects seasonal profile quotas. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalProfileQuota) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalProfileQuota]) -> list[SeasonalProfileQuota]:
        matched: list[SeasonalProfileQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_profile_quotas(
    store: SeasonalProfileQuotaStore,
    query: SeasonalProfileQuotaQuery,
) -> list[SeasonalProfileQuota]:
    return query.apply(store.list())


class SeasonalProfileQuotaFactor(Protocol):
    """One step of the seasonal profile quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalProfileQuota, value: float) -> float: ...


@dataclass
class FlaggedSeasonalProfileQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalProfileQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalProfileQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalProfileQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSeasonalProfileQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalProfileQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSeasonalProfileQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalProfileQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalProfileQuotaEngine:
    """Runs the seasonal profile quota steps in order and keeps a trace of each."""

    steps: list[SeasonalProfileQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalProfileQuota) -> float:
        current = item.effective_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalProfileQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_profile_quota_engine(flags: Registry) -> SeasonalProfileQuotaEngine:
    return SeasonalProfileQuotaEngine(
        steps=[FlaggedSeasonalProfileQuotaAdjuster(flags=flags, flag="seasonal-profile-quota-batched", percent=-9.0), CapSeasonalProfileQuotaAdjuster(cap=47397.0), RoundingSeasonalProfileQuotaAdjuster(step=0.25), MinimumSeasonalProfileQuotaAdjuster(minimum=3.0)],
        trace=[],
        floor=4.2,
        ceiling=75204.5,
    )


@dataclass
class SeasonalProfileQuotaView:
    """How screens and exports show a seasonal profile quota."""

    code: str
    label_text: str
    accuracy: str
    title: str
    contact_email: str
    channel: str
    maximum: str
    duration_minutes: str
    margin: str
    summary: str
    status_label: str


def to_seasonal_profile_quota_view(item: SeasonalProfileQuota) -> SeasonalProfileQuotaView:
    return SeasonalProfileQuotaView(
        code=item.code,
        label_text=truncate(item.label, 40),
        accuracy=format(item.accuracy, ".2f"),
        title=item.title,
        contact_email=item.contact_email,
        channel=item.channel,
        maximum=format(item.maximum, ".2f"),
        duration_minutes=str(item.duration_minutes),
        margin=format(item.margin, ".2f"),
        summary=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_profile_quota_views(items: list[SeasonalProfileQuota]) -> list[SeasonalProfileQuotaView]:
    views: list[SeasonalProfileQuotaView] = []
    for item in items:
        views.append(to_seasonal_profile_quota_view(item))
    return views


def sum_seasonal_profile_quota_view(view: SeasonalProfileQuotaView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_maximum = float(view.maximum)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_accuracy + parsed_maximum + float(parsed_duration_minutes)


def seasonal_profile_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4537.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4537.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_profile_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_seasonal_profile_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-profile-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_quarantine_summaries_for_quota(items: list[QuarantineSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_seasonal_profile_quotas_from_summary(items: list[QuarantineSummary]) -> list[SeasonalProfileQuota]:
    out: list[SeasonalProfileQuota] = []
    for item in items:
        derived = new_seasonal_profile_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_seasonal_profile_quota(item: SeasonalProfileQuota) -> str:
    return lenient_quarantine_batch_bucket(item.effective_value())
