"""Certification forecasts: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.checkpoint.classification_proposal import (
    normalize_classification_proposal_code,
)
from acme_data.domains.catalogops.classification.checkpoint.classification_quota import ClassificationQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CertificationForecastStatus(StrEnum):
    """Where a certification forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CertificationForecast:
    """A certification forecast. Its code is unique within a tenant."""

    code: str
    label: str
    discount: float
    source: str
    model_id: str
    ends_at: int
    reviewer: str
    status: CertificationForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CertificationForecastStatus) -> bool:
        match self.status:
            case CertificationForecastStatus.PROPOSED:
                match next_:
                    case CertificationForecastStatus.APPROVED | CertificationForecastStatus.WITHDRAWN:
                        return True
                return False
            case CertificationForecastStatus.APPROVED:
                return next_ == CertificationForecastStatus.WITHDRAWN
            case CertificationForecastStatus.REJECTED:
                match next_:
                    case CertificationForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_exposure(self) -> float:
        return round(float(self.ends_at) * self.discount, 2)

    def copy(self) -> CertificationForecast:
        return CertificationForecast(
            code=self.code,
            label=self.label,
            discount=self.discount,
            source=self.source,
            model_id=self.model_id,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_certification_forecast(code: str, label: str) -> CertificationForecast:
    """Starts a certification forecast in status proposed."""
    return CertificationForecast(
        code=code,
        label=label,
        discount=0.0,
        source="",
        model_id="",
        ends_at=0,
        reviewer="",
        status=CertificationForecastStatus.PROPOSED,
    )


class CertificationForecastRule(Protocol):
    """A rule a certification forecast must pass. Check returns its problems, or none."""

    def check(self, item: CertificationForecast) -> list[str]: ...


@dataclass
class CertificationForecastCodeLengthRule:
    max_length: int

    def check(self, item: CertificationForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationForecastRequiredCodeRule:
    message: str

    def check(self, item: CertificationForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationForecastLabelLengthRule:
    max_length: int

    def check(self, item: CertificationForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationForecastCodePrefixRule:
    prefix: str

    def check(self, item: CertificationForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationForecastRequiredLabelRule:
    message: str

    def check(self, item: CertificationForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationForecastValidator:
    """Runs every rule of a certification forecast."""

    rules: list[CertificationForecastRule]

    def validate(self, item: CertificationForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_forecast_validator() -> CertificationForecastValidator:
    return CertificationForecastValidator(
        rules=[CertificationForecastCodeLengthRule(max_length=1000), CertificationForecastRequiredCodeRule(message="certification forecast needs a value"), CertificationForecastLabelLengthRule(max_length=3600), CertificationForecastCodePrefixRule(prefix="X"), CertificationForecastRequiredLabelRule(message="certification forecast needs an entry")],
    )


class CertificationForecastStore(Protocol):
    """Keeps certification forecasts by code."""

    def find(self, code: str) -> CertificationForecast | None: ...

    def save(self, item: CertificationForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationForecast]: ...


@dataclass
class MemoryCertificationForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationForecast]
    order: list[str]

    def find(self, code: str) -> CertificationForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationForecast) -> None:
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

    def list(self) -> list[CertificationForecast]:
        out: list[CertificationForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_forecast_store() -> CertificationForecastStore:
    return MemoryCertificationForecastStore(items={}, order=[])


@dataclass
class CachedCertificationForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationForecastStore
    entries: dict[str, CertificationForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationForecast]:
        return self.inner.list()


def new_cached_certification_forecast_store(
    inner: MemoryCertificationForecastStore,
    ttl: int,
    clock: Clock,
) -> CertificationForecastStore:
    return CachedCertificationForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationForecastQuery:
    """Selects certification forecasts. Empty fields match all."""

    source: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationForecast) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationForecast]) -> list[CertificationForecast]:
        matched: list[CertificationForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_forecasts(
    store: CertificationForecastStore,
    query: CertificationForecastQuery,
) -> list[CertificationForecast]:
    return query.apply(store.list())


class CertificationForecastStep(Protocol):
    """One step of the certification forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationForecast, value: float) -> float: ...


@dataclass
class SourceCertificationForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CertificationForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCertificationForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCertificationForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationForecastEngine:
    """Runs the certification forecast steps in order and keeps a trace of each."""

    steps: list[CertificationForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationForecast) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_forecast_engine() -> CertificationForecastEngine:
    return CertificationForecastEngine(
        steps=[SourceCertificationForecastAdjuster(factors={"retail": 0.94}), MinimumCertificationForecastAdjuster(minimum=36.8), RoundingCertificationForecastAdjuster(step=0.1)],
        trace=[],
        floor=1.9,
        ceiling=57557.6,
    )


@dataclass
class CertificationForecastView:
    """How screens and exports show a certification forecast."""

    code: str
    label: str
    discount_text: str
    source_text: str
    model_id: str
    ends_at: str
    reviewer_text: str
    status_label: str


def to_certification_forecast_view(item: CertificationForecast) -> CertificationForecastView:
    return CertificationForecastView(
        code=item.code,
        label=item.label,
        discount_text=format(item.discount, ".2f"),
        source_text=item.source,
        model_id=truncate(item.model_id, 120),
        ends_at=str(item.ends_at),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_certification_forecast_views(items: list[CertificationForecast]) -> list[CertificationForecastView]:
    views: list[CertificationForecastView] = []
    for item in items:
        views.append(to_certification_forecast_view(item))
    return views


def sum_certification_forecast_view(view: CertificationForecastView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_discount + float(parsed_ends_at)


def probe_certification_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def certification_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4200.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4200.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_certification_forecast(score: float) -> str:
    """Names the band a certification forecast score falls in."""
    if score < 23.1:
        return "critical"
    if score < 42.5:
        return "minimal"
    return "medium"


def normalize_certification_forecast_code(code: str) -> str:
    """Puts a certification forecast code in its canonical CF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CF-"):
        return clean
    return f"CF-{clean.replace(' ', '-')}"


def summarize_classification_quotas_for_forecast(items: list[ClassificationQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_certification_forecasts_from_quota(items: list[ClassificationQuota]) -> list[CertificationForecast]:
    out: list[CertificationForecast] = []
    for item in items:
        derived = new_certification_forecast(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_certification_forecast(item: CertificationForecast) -> str:
    return normalize_classification_proposal_code(item.code)
