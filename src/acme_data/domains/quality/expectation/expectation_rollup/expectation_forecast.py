"""Expectation forecasts: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExpectationForecastStatus(StrEnum):
    """Where a expectation forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExpectationForecast:
    """The record of a expectation forecast and its current status."""

    code: str
    label: str
    channel: str
    owner_id: str
    maximum: float
    revision: int
    external_ref: str
    attempts: int
    bytes_scanned: int
    null_ratio: float
    status: ExpectationForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationForecastStatus) -> bool:
        match self.status:
            case ExpectationForecastStatus.REQUESTED:
                return next_ == ExpectationForecastStatus.EXPIRED
            case ExpectationForecastStatus.GRANTED:
                match next_:
                    case ExpectationForecastStatus.REVOKED | ExpectationForecastStatus.EXPIRED:
                        return True
                return False
            case ExpectationForecastStatus.REVOKED:
                match next_:
                    case ExpectationForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(self.maximum + float(self.revision), 2)

    def copy(self) -> ExpectationForecast:
        return ExpectationForecast(
            code=self.code,
            label=self.label,
            channel=self.channel,
            owner_id=self.owner_id,
            maximum=self.maximum,
            revision=self.revision,
            external_ref=self.external_ref,
            attempts=self.attempts,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_expectation_forecast(code: str, label: str) -> ExpectationForecast:
    """Starts a expectation forecast in status requested."""
    return ExpectationForecast(
        code=code,
        label=label,
        channel="",
        owner_id="",
        maximum=0.0,
        revision=0,
        external_ref="",
        attempts=0,
        bytes_scanned=0,
        null_ratio=0.0,
        status=ExpectationForecastStatus.REQUESTED,
    )


class ExpectationForecastRule(Protocol):
    """A rule a expectation forecast must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationForecast) -> list[str]: ...


@dataclass
class ExpectationForecastRequiredChannelRule:
    message: str

    def check(self, item: ExpectationForecast) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationForecastOwnerIdLengthRule:
    max_length: int

    def check(self, item: ExpectationForecast) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationForecastRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationForecast) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationForecastCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationForecastAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationForecast) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ExpectationForecastLabelLengthRule:
    max_length: int

    def check(self, item: ExpectationForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationForecastValidator:
    """Runs every rule of a expectation forecast."""

    rules: list[ExpectationForecastRule]

    def validate(self, item: ExpectationForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_forecast_validator() -> ExpectationForecastValidator:
    return ExpectationForecastValidator(
        rules=[ExpectationForecastRequiredChannelRule(message="expectation forecast needs a value"), ExpectationForecastOwnerIdLengthRule(max_length=3600), ExpectationForecastRevisionRangeRule(min=16, max=1000), ExpectationForecastCodePrefixRule(prefix="Q"), ExpectationForecastAttemptsRangeRule(min=32, max=255), ExpectationForecastLabelLengthRule(max_length=120)],
    )


class ExpectationForecastStore(Protocol):
    """Keeps expectation forecasts by code."""

    def find(self, code: str) -> ExpectationForecast | None: ...

    def save(self, item: ExpectationForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationForecast]: ...


@dataclass
class MemoryExpectationForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationForecast]
    order: list[str]

    def find(self, code: str) -> ExpectationForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationForecast) -> None:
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

    def list(self) -> list[ExpectationForecast]:
        out: list[ExpectationForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_forecast_store() -> ExpectationForecastStore:
    return MemoryExpectationForecastStore(items={}, order=[])


@dataclass
class CachedExpectationForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationForecastStore
    entries: dict[str, ExpectationForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationForecast]:
        return self.inner.list()


def new_cached_expectation_forecast_store(
    inner: MemoryExpectationForecastStore,
    ttl: int,
    clock: Clock,
) -> ExpectationForecastStore:
    return CachedExpectationForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationForecastQuery:
    """Selects expectation forecasts. Empty fields match all."""

    channel: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationForecast) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationForecast]) -> list[ExpectationForecast]:
        matched: list[ExpectationForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_forecasts(
    store: ExpectationForecastStore,
    query: ExpectationForecastQuery,
) -> list[ExpectationForecast]:
    return query.apply(store.list())


@dataclass
class ExpectationForecastView:
    """How screens and exports show a expectation forecast."""

    code: str
    label_text: str
    channel_text: str
    owner_id: str
    maximum_text: str
    revision: str
    external_ref: str
    attempts: str
    bytes_scanned: str
    null_ratio: str
    status_label: str


def to_expectation_forecast_view(item: ExpectationForecast) -> ExpectationForecastView:
    return ExpectationForecastView(
        code=item.code,
        label_text=truncate(item.label, 64),
        channel_text=truncate(item.channel, 40),
        owner_id=item.owner_id,
        maximum_text=format(item.maximum, ".2f"),
        revision=str(item.revision),
        external_ref=truncate(item.external_ref, 64),
        attempts=str(item.attempts),
        bytes_scanned=str(item.bytes_scanned),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_forecast_views(items: list[ExpectationForecast]) -> list[ExpectationForecastView]:
    views: list[ExpectationForecastView] = []
    for item in items:
        views.append(to_expectation_forecast_view(item))
    return views


def sum_expectation_forecast_view(view: ExpectationForecastView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_revision = int(view.revision)
    parsed_attempts = int(view.attempts)
    return parsed_maximum + float(parsed_revision) + float(parsed_attempts)


@dataclass
class ExpectationForecastReport:
    """Totals of expectation forecasts by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_expectation_forecast_report(
    title: str,
    items: list[ExpectationForecast],
    clock: Clock,
) -> ExpectationForecastReport:
    groups: dict[str, list[ExpectationForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExpectationForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ExpectationForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExpectationForecastDesk:
    """Moves expectation forecasts through their life cycle and keeps a journal of what it did."""

    store: ExpectationForecastStore
    validator: ExpectationForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_expectation_forecast_desk(store: ExpectationForecastStore, clock: Clock) -> ExpectationForecastDesk:
    return ExpectationForecastDesk(
        store=store,
        validator=default_expectation_forecast_validator(),
        clock=clock,
        journal=[],
    )


def expectation_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def expectation_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_expectation_forecast_code(code: str) -> str:
    """Puts a expectation forecast code in its canonical EF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EF-"):
        return clean
    return f"EF-{clean.replace(' ', '-')}"


def expectation_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
