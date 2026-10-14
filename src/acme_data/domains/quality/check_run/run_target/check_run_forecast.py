"""Check run forecasts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CheckRunForecastStatus(StrEnum):
    """Where a check run forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CheckRunForecast:
    """A check run forecast. Its code is unique within a tenant."""

    code: str
    name: str
    minimum: float
    margin: float
    model_id: str
    locale: str
    description: str
    contact_email: str
    status: CheckRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunForecastStatus) -> bool:
        match self.status:
            case CheckRunForecastStatus.REQUESTED:
                return next_ == CheckRunForecastStatus.GRANTED or next_ == CheckRunForecastStatus.REVOKED
            case CheckRunForecastStatus.GRANTED:
                match next_:
                    case CheckRunForecastStatus.REVOKED | CheckRunForecastStatus.EXPIRED:
                        return True
                return False
            case CheckRunForecastStatus.REVOKED:
                match next_:
                    case CheckRunForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'check run forecast'} {self.code}"

    def net_volume(self) -> float:
        return round(self.margin + self.minimum, 2)

    def copy(self) -> CheckRunForecast:
        return CheckRunForecast(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            margin=self.margin,
            model_id=self.model_id,
            locale=self.locale,
            description=self.description,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_check_run_forecast(code: str, name: str) -> CheckRunForecast:
    """Starts a check run forecast in status requested."""
    return CheckRunForecast(
        code=code,
        name=name,
        minimum=0.0,
        margin=0.0,
        model_id="",
        locale="",
        description="",
        contact_email="",
        status=CheckRunForecastStatus.REQUESTED,
    )


class CheckRunForecastRule(Protocol):
    """A rule a check run forecast must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunForecast) -> list[str]: ...


@dataclass
class CheckRunForecastModelIdLengthRule:
    max_length: int

    def check(self, item: CheckRunForecast) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunForecastRequiredCodeRule:
    message: str

    def check(self, item: CheckRunForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunForecastCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunForecastAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: CheckRunForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class CheckRunForecastValidator:
    """Runs every rule of a check run forecast."""

    rules: list[CheckRunForecastRule]

    def validate(self, item: CheckRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_forecast_validator() -> CheckRunForecastValidator:
    return CheckRunForecastValidator(
        rules=[CheckRunForecastModelIdLengthRule(max_length=16), CheckRunForecastRequiredCodeRule(message="check run forecast needs an entry"), CheckRunForecastCodeLengthRule(max_length=86400), CheckRunForecastAllowedContactEmailRule(allowed=["tiered", "capped", "weighted"])],
    )


class CheckRunForecastStore(Protocol):
    """Keeps check run forecasts by code."""

    def find(self, code: str) -> CheckRunForecast | None: ...

    def save(self, item: CheckRunForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunForecast]: ...


@dataclass
class MemoryCheckRunForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunForecast]
    order: list[str]

    def find(self, code: str) -> CheckRunForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunForecast) -> None:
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

    def list(self) -> list[CheckRunForecast]:
        out: list[CheckRunForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_forecast_store() -> CheckRunForecastStore:
    return MemoryCheckRunForecastStore(items={}, order=[])


@dataclass
class CachedCheckRunForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunForecastStore
    entries: dict[str, CheckRunForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunForecast]:
        return self.inner.list()


def new_cached_check_run_forecast_store(
    inner: MemoryCheckRunForecastStore,
    ttl: int,
    clock: Clock,
) -> CheckRunForecastStore:
    return CachedCheckRunForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunForecastQuery:
    """Selects check run forecasts. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunForecast) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunForecast]) -> list[CheckRunForecast]:
        matched: list[CheckRunForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_forecasts(store: CheckRunForecastStore, query: CheckRunForecastQuery) -> list[CheckRunForecast]:
    return query.apply(store.list())


@dataclass
class CheckRunForecastView:
    """How screens and exports show a check run forecast."""

    code: str
    name: str
    minimum: str
    margin: str
    model_id: str
    locale_text: str
    description: str
    contact_email: str
    status_label: str


def to_check_run_forecast_view(item: CheckRunForecast) -> CheckRunForecastView:
    return CheckRunForecastView(
        code=truncate(item.code, 64),
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        margin=format(item.margin, ".2f"),
        model_id=truncate(item.model_id, 64),
        locale_text=item.locale,
        description=item.description,
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_forecast_views(items: list[CheckRunForecast]) -> list[CheckRunForecastView]:
    views: list[CheckRunForecastView] = []
    for item in items:
        views.append(to_check_run_forecast_view(item))
    return views


def sum_check_run_forecast_view(view: CheckRunForecastView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_margin = float(view.margin)
    return parsed_minimum + parsed_margin


@dataclass
class CheckRunForecastCoordinator:
    """Moves check run forecasts through their life cycle and keeps a journal of what it did."""

    store: CheckRunForecastStore
    validator: CheckRunForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_check_run_forecast_coordinator(store: CheckRunForecastStore, clock: Clock) -> CheckRunForecastCoordinator:
    return CheckRunForecastCoordinator(
        store=store,
        validator=default_check_run_forecast_validator(),
        clock=clock,
        journal=[],
    )


def check_run_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def check_run_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_check_run_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_check_run_forecast_code(code: str) -> str:
    """Puts a check run forecast code in its canonical CRF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRF-"):
        return clean
    return f"CRF-{clean.replace(' ', '-')}"
