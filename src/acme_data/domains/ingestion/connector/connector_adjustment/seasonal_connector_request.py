"""Seasonal connector requests: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalConnectorRequestStatus(StrEnum):
    """Where a seasonal connector request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalConnectorRequest:
    """A seasonal connector request as the connector team keeps it."""

    code: str
    name: str
    owner_id: str
    margin: float
    revision: int
    window_days: int
    rate: float
    budget: float
    unit: str
    drift: float
    accuracy: float
    status: SeasonalConnectorRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConnectorRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConnectorRequestStatus) -> bool:
        match self.status:
            case SeasonalConnectorRequestStatus.CREATED:
                match next_:
                    case SeasonalConnectorRequestStatus.VALIDATED | SeasonalConnectorRequestStatus.RETIRED:
                        return True
                return False
            case SeasonalConnectorRequestStatus.VALIDATED:
                match next_:
                    case SeasonalConnectorRequestStatus.PUBLISHED | SeasonalConnectorRequestStatus.RETIRED:
                        return True
                return False
            case SeasonalConnectorRequestStatus.PUBLISHED:
                return next_ == SeasonalConnectorRequestStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalConnectorRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal connector request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(float(self.revision) - self.accuracy, 2)

    def copy(self) -> SeasonalConnectorRequest:
        return SeasonalConnectorRequest(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            margin=self.margin,
            revision=self.revision,
            window_days=self.window_days,
            rate=self.rate,
            budget=self.budget,
            unit=self.unit,
            drift=self.drift,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_connector_request(code: str, name: str) -> SeasonalConnectorRequest:
    """Starts a seasonal connector request in status created."""
    return SeasonalConnectorRequest(
        code=code,
        name=name,
        owner_id="",
        margin=0.0,
        revision=0,
        window_days=0,
        rate=0.0,
        budget=0.0,
        unit="",
        drift=0.0,
        accuracy=0.0,
        status=SeasonalConnectorRequestStatus.CREATED,
    )


class SeasonalConnectorRequestRule(Protocol):
    """A rule a seasonal connector request must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConnectorRequest) -> list[str]: ...


@dataclass
class SeasonalConnectorRequestRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalConnectorRequest) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConnectorRequestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalConnectorRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConnectorRequestMarginRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalConnectorRequest) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class SeasonalConnectorRequestRequiredNameRule:
    message: str

    def check(self, item: SeasonalConnectorRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorRequestRequiredUnitRule:
    message: str

    def check(self, item: SeasonalConnectorRequest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorRequestRequiredCodeRule:
    message: str

    def check(self, item: SeasonalConnectorRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConnectorRequestValidator:
    """Runs every rule of a seasonal connector request."""

    rules: list[SeasonalConnectorRequestRule]

    def validate(self, item: SeasonalConnectorRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalConnectorRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConnectorRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_connector_request_validator() -> SeasonalConnectorRequestValidator:
    return SeasonalConnectorRequestValidator(
        rules=[SeasonalConnectorRequestRateRangeRule(min=9.7, max=3313.6), SeasonalConnectorRequestCodeLengthRule(max_length=64), SeasonalConnectorRequestMarginRangeRule(min=6.6, max=1076.0), SeasonalConnectorRequestRequiredNameRule(message="seasonal connector request needs this field"), SeasonalConnectorRequestRequiredUnitRule(message="seasonal connector request needs a value"), SeasonalConnectorRequestRequiredCodeRule(message="seasonal connector request needs an entry")],
    )


class SeasonalConnectorRequestStore(Protocol):
    """Keeps seasonal connector requests by code."""

    def find(self, code: str) -> SeasonalConnectorRequest | None: ...

    def save(self, item: SeasonalConnectorRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConnectorRequest]: ...


@dataclass
class MemorySeasonalConnectorRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConnectorRequest]
    order: list[str]

    def find(self, code: str) -> SeasonalConnectorRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConnectorRequest) -> None:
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

    def list(self) -> list[SeasonalConnectorRequest]:
        out: list[SeasonalConnectorRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_connector_request_store() -> SeasonalConnectorRequestStore:
    return MemorySeasonalConnectorRequestStore(items={}, order=[])


@dataclass
class CachedSeasonalConnectorRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConnectorRequestStore
    entries: dict[str, SeasonalConnectorRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConnectorRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConnectorRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConnectorRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConnectorRequest]:
        return self.inner.list()


def new_cached_seasonal_connector_request_store(
    inner: MemorySeasonalConnectorRequestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConnectorRequestStore:
    return CachedSeasonalConnectorRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConnectorRequestQuery:
    """Selects seasonal connector requests. Empty fields match all."""

    unit: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConnectorRequest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConnectorRequest]) -> list[SeasonalConnectorRequest]:
        matched: list[SeasonalConnectorRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_connector_requests(
    store: SeasonalConnectorRequestStore,
    query: SeasonalConnectorRequestQuery,
) -> list[SeasonalConnectorRequest]:
    return query.apply(store.list())


class SeasonalConnectorRequestModifier(Protocol):
    """One step of the seasonal connector request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConnectorRequest, value: float) -> float: ...


@dataclass
class RoundingSeasonalConnectorRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalConnectorRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitSeasonalConnectorRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: SeasonalConnectorRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalConnectorRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalConnectorRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalConnectorRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalConnectorRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalConnectorRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalConnectorRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalConnectorRequestMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: SeasonalConnectorRequest, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class SeasonalConnectorRequestEngine:
    """Runs the seasonal connector request steps in order and keeps a trace of each."""

    steps: list[SeasonalConnectorRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalConnectorRequest) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalConnectorRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_connector_request_engine(flags: Registry) -> SeasonalConnectorRequestEngine:
    return SeasonalConnectorRequestEngine(
        steps=[RoundingSeasonalConnectorRequestAdjuster(step=0.25), UnitSeasonalConnectorRequestAdjuster(factors={"retail": 1.16, "north": 0.99, "south": 1.21}), CapSeasonalConnectorRequestAdjuster(cap=23280.0), TieredSeasonalConnectorRequestAdjuster(bounds=[1495.0, 1582.0, 3003.0, 3524.0], rates=[1.0, 0.89, 0.99, 1.04]), FlaggedSeasonalConnectorRequestAdjuster(flags=flags, flag="seasonal-connector-request-primary", percent=-5.9), SeasonalConnectorRequestMarginOffsetAdjuster(weight=0.65)],
        trace=[],
        floor=1.6,
        ceiling=55666.2,
    )


@dataclass
class SeasonalConnectorRequestView:
    """How screens and exports show a seasonal connector request."""

    code: str
    name_text: str
    owner_id: str
    margin: str
    revision: str
    window_days_text: str
    rate: str
    budget: str
    unit_text: str
    drift: str
    accuracy: str
    status_label: str


def to_seasonal_connector_request_view(item: SeasonalConnectorRequest) -> SeasonalConnectorRequestView:
    return SeasonalConnectorRequestView(
        code=item.code,
        name_text=item.name,
        owner_id=item.owner_id,
        margin=format(item.margin, ".2f"),
        revision=str(item.revision),
        window_days_text=str(item.window_days),
        rate=format(item.rate, ".2f"),
        budget=format(item.budget, ".2f"),
        unit_text=item.unit,
        drift=format(item.drift, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_connector_request_views(
    items: list[SeasonalConnectorRequest],
) -> list[SeasonalConnectorRequestView]:
    views: list[SeasonalConnectorRequestView] = []
    for item in items:
        views.append(to_seasonal_connector_request_view(item))
    return views


def sum_seasonal_connector_request_view(view: SeasonalConnectorRequestView) -> float:
    parsed_margin = float(view.margin)
    parsed_revision = int(view.revision)
    parsed_window_days = int(view.window_days_text)
    return parsed_margin + float(parsed_revision) + float(parsed_window_days)


@dataclass
class SeasonalConnectorRequestWorkflow:
    """Moves seasonal connector requests through their life cycle and keeps a journal of what it did."""

    store: SeasonalConnectorRequestStore
    validator: SeasonalConnectorRequestValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalConnectorRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal connector request {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalConnectorRequestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal connector request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalConnectorRequestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal connector request {code} not found")
        result = self.engine.price(item)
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


def new_seasonal_connector_request_workflow(
    store: SeasonalConnectorRequestStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalConnectorRequestWorkflow:
    return SeasonalConnectorRequestWorkflow(
        store=store,
        validator=default_seasonal_connector_request_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_connector_request_engine(flags),
    )


def seasonal_connector_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def seasonal_connector_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29753.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29753.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_seasonal_connector_request_code(code: str) -> str:
    """Puts a seasonal connector request code in its canonical SCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCR-"):
        return clean
    return f"SCR-{clean.replace(' ', '-')}"
