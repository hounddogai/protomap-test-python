"""Manual incident forecasts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualIncidentForecastStatus(StrEnum):
    """Where a manual incident forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualIncidentForecast:
    """A manual incident forecast as the incident team keeps it."""

    code: str
    label: str
    quantity: int
    drift: float
    title: str
    rate: float
    contact_email: str
    approved: bool
    currency: str
    cost: float
    status: ManualIncidentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIncidentForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualIncidentForecastStatus) -> bool:
        match self.status:
            case ManualIncidentForecastStatus.DRAFT:
                match next_:
                    case ManualIncidentForecastStatus.ACTIVE:
                        return True
                return False
            case ManualIncidentForecastStatus.PENDING:
                match next_:
                    case ManualIncidentForecastStatus.CLOSED:
                        return True
                return False
            case ManualIncidentForecastStatus.ACTIVE:
                match next_:
                    case ManualIncidentForecastStatus.SUSPENDED | ManualIncidentForecastStatus.CLOSED:
                        return True
                return False
            case ManualIncidentForecastStatus.SUSPENDED:
                match next_:
                    case ManualIncidentForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualIncidentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual incident forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.quantity) * self.cost, 2)

    def copy(self) -> ManualIncidentForecast:
        return ManualIncidentForecast(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            drift=self.drift,
            title=self.title,
            rate=self.rate,
            contact_email=self.contact_email,
            approved=self.approved,
            currency=self.currency,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_incident_forecast(code: str, label: str) -> ManualIncidentForecast:
    """Starts a manual incident forecast in status draft."""
    return ManualIncidentForecast(
        code=code,
        label=label,
        quantity=0,
        drift=0.0,
        title="",
        rate=0.0,
        contact_email="",
        approved=False,
        currency="",
        cost=0.0,
        status=ManualIncidentForecastStatus.DRAFT,
    )


class ManualIncidentForecastRule(Protocol):
    """A rule a manual incident forecast must pass. Check returns its problems, or none."""

    def check(self, item: ManualIncidentForecast) -> list[str]: ...


@dataclass
class ManualIncidentForecastCodeLengthRule:
    max_length: int

    def check(self, item: ManualIncidentForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIncidentForecastApprovedGuardRule:
    limit: int

    def check(self, item: ManualIncidentForecast) -> list[str]:
        if item.approved and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while approved"]
        return []


@dataclass
class ManualIncidentForecastAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: ManualIncidentForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is stale"]
        return []


@dataclass
class ManualIncidentForecastValidator:
    """Runs every rule of a manual incident forecast."""

    rules: list[ManualIncidentForecastRule]

    def validate(self, item: ManualIncidentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualIncidentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIncidentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_incident_forecast_validator() -> ManualIncidentForecastValidator:
    return ManualIncidentForecastValidator(
        rules=[ManualIncidentForecastCodeLengthRule(max_length=3600), ManualIncidentForecastApprovedGuardRule(limit=255), ManualIncidentForecastAllowedContactEmailRule(allowed=["primary", "batched"])],
    )


class ManualIncidentForecastStore(Protocol):
    """Keeps manual incident forecasts by code."""

    def find(self, code: str) -> ManualIncidentForecast | None: ...

    def save(self, item: ManualIncidentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualIncidentForecast]: ...


@dataclass
class MemoryManualIncidentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualIncidentForecast]
    order: list[str]

    def find(self, code: str) -> ManualIncidentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualIncidentForecast) -> None:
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

    def list(self) -> list[ManualIncidentForecast]:
        out: list[ManualIncidentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_incident_forecast_store() -> ManualIncidentForecastStore:
    return MemoryManualIncidentForecastStore(items={}, order=[])


@dataclass
class CachedManualIncidentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualIncidentForecastStore
    entries: dict[str, ManualIncidentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualIncidentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualIncidentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualIncidentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualIncidentForecast]:
        return self.inner.list()


def new_cached_manual_incident_forecast_store(
    inner: MemoryManualIncidentForecastStore,
    ttl: int,
    clock: Clock,
) -> ManualIncidentForecastStore:
    return CachedManualIncidentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualIncidentForecastQuery:
    """Selects manual incident forecasts. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualIncidentForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualIncidentForecast]) -> list[ManualIncidentForecast]:
        matched: list[ManualIncidentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_incident_forecasts(
    store: ManualIncidentForecastStore,
    query: ManualIncidentForecastQuery,
) -> list[ManualIncidentForecast]:
    return query.apply(store.list())


@dataclass
class ManualIncidentForecastView:
    """How screens and exports show a manual incident forecast."""

    code_text: str
    label: str
    quantity: str
    drift_text: str
    title_text: str
    rate_text: str
    contact_email: str
    approved: str
    currency: str
    cost_text: str
    status_label: str


def to_manual_incident_forecast_view(item: ManualIncidentForecast) -> ManualIncidentForecastView:
    return ManualIncidentForecastView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 64),
        quantity=str(item.quantity),
        drift_text=format(item.drift, ".2f"),
        title_text=item.title,
        rate_text=format(item.rate, ".2f"),
        contact_email=item.contact_email,
        approved=f"{item.approved}",
        currency=truncate(item.currency, 40),
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_incident_forecast_views(items: list[ManualIncidentForecast]) -> list[ManualIncidentForecastView]:
    views: list[ManualIncidentForecastView] = []
    for item in items:
        views.append(to_manual_incident_forecast_view(item))
    return views


def sum_manual_incident_forecast_view(view: ManualIncidentForecastView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_drift = float(view.drift_text)
    parsed_rate = float(view.rate_text)
    return float(parsed_quantity) + parsed_drift + parsed_rate


@dataclass
class ManualIncidentForecastDesk:
    """Moves manual incident forecasts through their life cycle and keeps a journal of what it did."""

    store: ManualIncidentForecastStore
    validator: ManualIncidentForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual incident forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualIncidentForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual incident forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualIncidentForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_manual_incident_forecast_desk(
    store: ManualIncidentForecastStore,
    clock: Clock,
) -> ManualIncidentForecastDesk:
    return ManualIncidentForecastDesk(
        store=store,
        validator=default_manual_incident_forecast_validator(),
        clock=clock,
        journal=[],
    )


def manual_incident_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def manual_incident_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_manual_incident_forecast(score: float) -> str:
    """Names the band a manual incident forecast score falls in."""
    if score < 2.7:
        return "medium"
    if score < 33.7:
        return "minimal"
    return "elevated"
