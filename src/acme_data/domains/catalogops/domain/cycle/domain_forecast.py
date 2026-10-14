"""Domain forecasts: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.summary.domain_estimate import domain_estimate_bucket
from acme_data.domains.catalogops.domain.summary.domain_summary import DomainSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DomainForecastStatus(StrEnum):
    """Where a domain forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DomainForecast:
    """The record of a domain forecast and its current status."""

    code: str
    label: str
    quantity: int
    country: str
    owner_id: str
    status: DomainForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DomainForecastStatus) -> bool:
        match self.status:
            case DomainForecastStatus.CREATED:
                return next_ == DomainForecastStatus.PUBLISHED
            case DomainForecastStatus.VALIDATED:
                match next_:
                    case DomainForecastStatus.PUBLISHED | DomainForecastStatus.RETIRED:
                        return True
                return False
            case DomainForecastStatus.PUBLISHED:
                match next_:
                    case DomainForecastStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'domain forecast'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> DomainForecast:
        return DomainForecast(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            country=self.country,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_domain_forecast(code: str, label: str) -> DomainForecast:
    """Starts a domain forecast in status created."""
    return DomainForecast(
        code=code,
        label=label,
        quantity=0,
        country="",
        owner_id="",
        status=DomainForecastStatus.CREATED,
    )


class DomainForecastRule(Protocol):
    """A rule a domain forecast must pass. Check returns its problems, or none."""

    def check(self, item: DomainForecast) -> list[str]: ...


@dataclass
class DomainForecastLabelLengthRule:
    max_length: int

    def check(self, item: DomainForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainForecastAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DomainForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class DomainForecastRequiredOwnerIdRule:
    message: str

    def check(self, item: DomainForecast) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainForecastOwnerIdLengthRule:
    max_length: int

    def check(self, item: DomainForecast) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainForecastCodeLengthRule:
    max_length: int

    def check(self, item: DomainForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainForecastValidator:
    """Runs every rule of a domain forecast."""

    rules: list[DomainForecastRule]

    def validate(self, item: DomainForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_forecast_validator() -> DomainForecastValidator:
    return DomainForecastValidator(
        rules=[DomainForecastLabelLengthRule(max_length=80), DomainForecastAllowedLabelRule(allowed=[]), DomainForecastRequiredOwnerIdRule(message="domain forecast needs a value"), DomainForecastOwnerIdLengthRule(max_length=16), DomainForecastCodeLengthRule(max_length=1000)],
    )


class DomainForecastStore(Protocol):
    """Keeps domain forecasts by code."""

    def find(self, code: str) -> DomainForecast | None: ...

    def save(self, item: DomainForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainForecast]: ...


@dataclass
class MemoryDomainForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainForecast]
    order: list[str]

    def find(self, code: str) -> DomainForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainForecast) -> None:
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

    def list(self) -> list[DomainForecast]:
        out: list[DomainForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_forecast_store() -> DomainForecastStore:
    return MemoryDomainForecastStore(items={}, order=[])


@dataclass
class CachedDomainForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainForecastStore
    entries: dict[str, DomainForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainForecast]:
        return self.inner.list()


def new_cached_domain_forecast_store(
    inner: MemoryDomainForecastStore,
    ttl: int,
    clock: Clock,
) -> DomainForecastStore:
    return CachedDomainForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainForecastQuery:
    """Selects domain forecasts. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainForecast) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainForecast]) -> list[DomainForecast]:
        matched: list[DomainForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_forecasts(store: DomainForecastStore, query: DomainForecastQuery) -> list[DomainForecast]:
    return query.apply(store.list())


@dataclass
class DomainForecastView:
    """How screens and exports show a domain forecast."""

    code_text: str
    label_text: str
    quantity: str
    country_text: str
    owner_id_text: str
    status_label: str


def to_domain_forecast_view(item: DomainForecast) -> DomainForecastView:
    return DomainForecastView(
        code_text=item.code,
        label_text=truncate(item.label, 40),
        quantity=str(item.quantity),
        country_text=item.country,
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_domain_forecast_views(items: list[DomainForecast]) -> list[DomainForecastView]:
    views: list[DomainForecastView] = []
    for item in items:
        views.append(to_domain_forecast_view(item))
    return views


def sum_domain_forecast_view(view: DomainForecastView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class DomainForecastDesk:
    """Moves domain forecasts through their life cycle and keeps a journal of what it did."""

    store: DomainForecastStore
    validator: DomainForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainForecastStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainForecastStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_domain_forecast_desk(store: DomainForecastStore, clock: Clock) -> DomainForecastDesk:
    return DomainForecastDesk(store=store, validator=default_domain_forecast_validator(), clock=clock, journal=[])


def domain_forecast_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_domain_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def domain_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84213.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84213.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_domain_summaries_for_forecast(items: list[DomainSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_domain_forecasts_from_summary(items: list[DomainSummary]) -> list[DomainForecast]:
    out: list[DomainForecast] = []
    for item in items:
        derived = new_domain_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_domain_forecast(item: DomainForecast) -> str:
    return domain_estimate_bucket(item.measured_value())
