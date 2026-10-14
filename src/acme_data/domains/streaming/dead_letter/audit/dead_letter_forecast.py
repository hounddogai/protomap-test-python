"""Dead letter forecasts: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.summary.replay_summary import ReplaySummary
from acme_data.domains.streaming.replay.summary.replay_variance import replay_variance_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DeadLetterForecastStatus(StrEnum):
    """Where a dead letter forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterForecast:
    """A dead letter forecast as the dead letter team keeps it."""

    code: str
    name: str
    partition: str
    dataset_id: str
    bytes_scanned: int
    score: float
    source: str
    retries: int
    locale: str
    row_count: int
    minimum: float
    status: DeadLetterForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterForecastStatus) -> bool:
        match self.status:
            case DeadLetterForecastStatus.PLANNED:
                match next_:
                    case DeadLetterForecastStatus.COMPLETED | DeadLetterForecastStatus.CANCELLED:
                        return True
                return False
            case DeadLetterForecastStatus.SCHEDULED:
                match next_:
                    case DeadLetterForecastStatus.COMPLETED | DeadLetterForecastStatus.CANCELLED:
                        return True
                return False
            case DeadLetterForecastStatus.IN_PROGRESS:
                return next_ == DeadLetterForecastStatus.CANCELLED
            case DeadLetterForecastStatus.COMPLETED:
                match next_:
                    case DeadLetterForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'dead letter forecast'} {self.code}"

    def net_total(self) -> float:
        return round(self.score * float(self.row_count), 2)

    def copy(self) -> DeadLetterForecast:
        return DeadLetterForecast(
            code=self.code,
            name=self.name,
            partition=self.partition,
            dataset_id=self.dataset_id,
            bytes_scanned=self.bytes_scanned,
            score=self.score,
            source=self.source,
            retries=self.retries,
            locale=self.locale,
            row_count=self.row_count,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dead_letter_forecast(code: str, name: str) -> DeadLetterForecast:
    """Starts a dead letter forecast in status planned."""
    return DeadLetterForecast(
        code=code,
        name=name,
        partition="",
        dataset_id="",
        bytes_scanned=0,
        score=0.0,
        source="",
        retries=0,
        locale="",
        row_count=0,
        minimum=0.0,
        status=DeadLetterForecastStatus.PLANNED,
    )


class DeadLetterForecastRule(Protocol):
    """A rule a dead letter forecast must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterForecast) -> list[str]: ...


@dataclass
class DeadLetterForecastRequiredNameRule:
    message: str

    def check(self, item: DeadLetterForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterForecastCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterForecastAllowedSourceRule:
    allowed: list[str]

    def check(self, item: DeadLetterForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is expired"]
        return []


@dataclass
class DeadLetterForecastRequiredDatasetIdRule:
    message: str

    def check(self, item: DeadLetterForecast) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterForecastDatasetIdLengthRule:
    max_length: int

    def check(self, item: DeadLetterForecast) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterForecastRequiredPartitionRule:
    message: str

    def check(self, item: DeadLetterForecast) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterForecastValidator:
    """Runs every rule of a dead letter forecast."""

    rules: list[DeadLetterForecastRule]

    def validate(self, item: DeadLetterForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_forecast_validator() -> DeadLetterForecastValidator:
    return DeadLetterForecastValidator(
        rules=[DeadLetterForecastRequiredNameRule(message="dead letter forecast needs an entry"), DeadLetterForecastCodeLengthRule(max_length=3600), DeadLetterForecastAllowedSourceRule(allowed=["capped", "seasonal"]), DeadLetterForecastRequiredDatasetIdRule(message="dead letter forecast needs a value"), DeadLetterForecastDatasetIdLengthRule(max_length=1000), DeadLetterForecastRequiredPartitionRule(message="dead letter forecast needs an entry")],
    )


class DeadLetterForecastStore(Protocol):
    """Keeps dead letter forecasts by code."""

    def find(self, code: str) -> DeadLetterForecast | None: ...

    def save(self, item: DeadLetterForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterForecast]: ...


@dataclass
class MemoryDeadLetterForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterForecast]
    order: list[str]

    def find(self, code: str) -> DeadLetterForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterForecast) -> None:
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

    def list(self) -> list[DeadLetterForecast]:
        out: list[DeadLetterForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_forecast_store() -> DeadLetterForecastStore:
    return MemoryDeadLetterForecastStore(items={}, order=[])


@dataclass
class CachedDeadLetterForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterForecastStore
    entries: dict[str, DeadLetterForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterForecast]:
        return self.inner.list()


def new_cached_dead_letter_forecast_store(
    inner: MemoryDeadLetterForecastStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterForecastStore:
    return CachedDeadLetterForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterForecastQuery:
    """Selects dead letter forecasts. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterForecast) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterForecast]) -> list[DeadLetterForecast]:
        matched: list[DeadLetterForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_forecasts(
    store: DeadLetterForecastStore,
    query: DeadLetterForecastQuery,
) -> list[DeadLetterForecast]:
    return query.apply(store.list())


@dataclass
class DeadLetterForecastView:
    """How screens and exports show a dead letter forecast."""

    code: str
    name: str
    partition: str
    dataset_id_text: str
    bytes_scanned_text: str
    score: str
    source: str
    retries_text: str
    locale: str
    row_count: str
    minimum: str
    status_label: str


def to_dead_letter_forecast_view(item: DeadLetterForecast) -> DeadLetterForecastView:
    return DeadLetterForecastView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 40),
        partition=truncate(item.partition, 64),
        dataset_id_text=item.dataset_id,
        bytes_scanned_text=str(item.bytes_scanned),
        score=format(item.score, ".2f"),
        source=item.source,
        retries_text=str(item.retries),
        locale=item.locale,
        row_count=str(item.row_count),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_forecast_views(items: list[DeadLetterForecast]) -> list[DeadLetterForecastView]:
    views: list[DeadLetterForecastView] = []
    for item in items:
        views.append(to_dead_letter_forecast_view(item))
    return views


def sum_dead_letter_forecast_view(view: DeadLetterForecastView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_score = float(view.score)
    parsed_retries = int(view.retries_text)
    return float(parsed_bytes_scanned) + parsed_score + float(parsed_retries)


@dataclass
class DeadLetterForecastManager:
    """Moves dead letter forecasts through their life cycle and keeps a journal of what it did."""

    store: DeadLetterForecastStore
    validator: DeadLetterForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterForecastStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterForecastStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_dead_letter_forecast_manager(store: DeadLetterForecastStore, clock: Clock) -> DeadLetterForecastManager:
    return DeadLetterForecastManager(
        store=store,
        validator=default_dead_letter_forecast_validator(),
        clock=clock,
        journal=[],
    )


def probe_dead_letter_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_dead_letter_forecast(score: float) -> str:
    """Names the band a dead letter forecast score falls in."""
    if score < 29.2:
        return "minimal"
    if score < 46.2:
        return "medium"
    return "critical"


def dead_letter_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_dead_letter_forecast_code(code: str) -> str:
    """Puts a dead letter forecast code in its canonical DLF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLF-"):
        return clean
    return f"DLF-{clean.replace(' ', '-')}"


def summarize_replay_summaries_for_forecast(items: list[ReplaySummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_dead_letter_forecasts_from_summary(items: list[ReplaySummary]) -> list[DeadLetterForecast]:
    out: list[DeadLetterForecast] = []
    for item in items:
        derived = new_dead_letter_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_dead_letter_forecast_extra(item: DeadLetterForecast) -> float:
    return replay_variance_weight(9, True)
