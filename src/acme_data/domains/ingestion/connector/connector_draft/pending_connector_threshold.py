"""Pending connector thresholds: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingConnectorThresholdStatus(StrEnum):
    """Where a pending connector threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingConnectorThreshold:
    """One pending connector threshold, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    channel: str
    unit: str
    attempts: int
    schema_version: int
    watermark: int
    minimum: float
    maximum: float
    status: PendingConnectorThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConnectorThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingConnectorThresholdStatus) -> bool:
        match self.status:
            case PendingConnectorThresholdStatus.PLANNED:
                return next_ == PendingConnectorThresholdStatus.IN_PROGRESS or next_ == PendingConnectorThresholdStatus.CANCELLED
            case PendingConnectorThresholdStatus.SCHEDULED:
                match next_:
                    case PendingConnectorThresholdStatus.IN_PROGRESS | PendingConnectorThresholdStatus.CANCELLED:
                        return True
                return False
            case PendingConnectorThresholdStatus.IN_PROGRESS:
                return next_ == PendingConnectorThresholdStatus.COMPLETED
            case PendingConnectorThresholdStatus.COMPLETED:
                return next_ == PendingConnectorThresholdStatus.CANCELLED
        return False

    def move_to(self, next_: PendingConnectorThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending connector threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(self.maximum - float(self.schema_version), 2)

    def copy(self) -> PendingConnectorThreshold:
        return PendingConnectorThreshold(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            channel=self.channel,
            unit=self.unit,
            attempts=self.attempts,
            schema_version=self.schema_version,
            watermark=self.watermark,
            minimum=self.minimum,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_connector_threshold(code: str, name: str) -> PendingConnectorThreshold:
    """Starts a pending connector threshold in status planned."""
    return PendingConnectorThreshold(
        code=code,
        name=name,
        model_id="",
        channel="",
        unit="",
        attempts=0,
        schema_version=0,
        watermark=0,
        minimum=0.0,
        maximum=0.0,
        status=PendingConnectorThresholdStatus.PLANNED,
    )


class PendingConnectorThresholdRule(Protocol):
    """A rule a pending connector threshold must pass. Check returns its problems, or none."""

    def check(self, item: PendingConnectorThreshold) -> list[str]: ...


@dataclass
class PendingConnectorThresholdAllowedUnitRule:
    allowed: list[str]

    def check(self, item: PendingConnectorThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is expired"]
        return []


@dataclass
class PendingConnectorThresholdNameLengthRule:
    max_length: int

    def check(self, item: PendingConnectorThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConnectorThresholdRequiredModelIdRule:
    message: str

    def check(self, item: PendingConnectorThreshold) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConnectorThresholdRequiredCodeRule:
    message: str

    def check(self, item: PendingConnectorThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConnectorThresholdModelIdLengthRule:
    max_length: int

    def check(self, item: PendingConnectorThreshold) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConnectorThresholdWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PendingConnectorThreshold) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class PendingConnectorThresholdValidator:
    """Runs every rule of a pending connector threshold."""

    rules: list[PendingConnectorThresholdRule]

    def validate(self, item: PendingConnectorThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingConnectorThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConnectorThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_connector_threshold_validator() -> PendingConnectorThresholdValidator:
    return PendingConnectorThresholdValidator(
        rules=[PendingConnectorThresholdAllowedUnitRule(allowed=["manual"]), PendingConnectorThresholdNameLengthRule(max_length=86400), PendingConnectorThresholdRequiredModelIdRule(message="pending connector threshold needs this field"), PendingConnectorThresholdRequiredCodeRule(message="pending connector threshold needs this field"), PendingConnectorThresholdModelIdLengthRule(max_length=64), PendingConnectorThresholdWatermarkRangeRule(min=80, max=255)],
    )


class PendingConnectorThresholdStore(Protocol):
    """Keeps pending connector thresholds by code."""

    def find(self, code: str) -> PendingConnectorThreshold | None: ...

    def save(self, item: PendingConnectorThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConnectorThreshold]: ...


@dataclass
class MemoryPendingConnectorThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConnectorThreshold]
    order: list[str]

    def find(self, code: str) -> PendingConnectorThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConnectorThreshold) -> None:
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

    def list(self) -> list[PendingConnectorThreshold]:
        out: list[PendingConnectorThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_connector_threshold_store() -> PendingConnectorThresholdStore:
    return MemoryPendingConnectorThresholdStore(items={}, order=[])


@dataclass
class CachedPendingConnectorThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConnectorThresholdStore
    entries: dict[str, PendingConnectorThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConnectorThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConnectorThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConnectorThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConnectorThreshold]:
        return self.inner.list()


def new_cached_pending_connector_threshold_store(
    inner: MemoryPendingConnectorThresholdStore,
    ttl: int,
    clock: Clock,
) -> PendingConnectorThresholdStore:
    return CachedPendingConnectorThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConnectorThresholdQuery:
    """Selects pending connector thresholds. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConnectorThreshold) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConnectorThreshold]) -> list[PendingConnectorThreshold]:
        matched: list[PendingConnectorThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_connector_thresholds(
    store: PendingConnectorThresholdStore,
    query: PendingConnectorThresholdQuery,
) -> list[PendingConnectorThreshold]:
    return query.apply(store.list())


@dataclass
class PendingConnectorThresholdView:
    """How screens and exports show a pending connector threshold."""

    code: str
    name: str
    model_id_text: str
    channel: str
    unit: str
    attempts: str
    schema_version: str
    watermark_text: str
    minimum_text: str
    maximum: str
    status_label: str


def to_pending_connector_threshold_view(item: PendingConnectorThreshold) -> PendingConnectorThresholdView:
    return PendingConnectorThresholdView(
        code=item.code,
        name=item.name,
        model_id_text=item.model_id,
        channel=item.channel,
        unit=item.unit,
        attempts=str(item.attempts),
        schema_version=str(item.schema_version),
        watermark_text=str(item.watermark),
        minimum_text=format(item.minimum, ".2f"),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_connector_threshold_views(
    items: list[PendingConnectorThreshold],
) -> list[PendingConnectorThresholdView]:
    views: list[PendingConnectorThresholdView] = []
    for item in items:
        views.append(to_pending_connector_threshold_view(item))
    return views


def sum_pending_connector_threshold_view(view: PendingConnectorThresholdView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_schema_version = int(view.schema_version)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_attempts) + float(parsed_schema_version) + float(parsed_watermark)


@dataclass
class PendingConnectorThresholdReport:
    """Totals of pending connector thresholds by channel."""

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


def build_pending_connector_threshold_report(
    title: str,
    items: list[PendingConnectorThreshold],
    clock: Clock,
) -> PendingConnectorThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingConnectorThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingConnectorThresholdService:
    """Moves pending connector thresholds through their life cycle and keeps a journal of what it did."""

    store: PendingConnectorThresholdStore
    validator: PendingConnectorThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending connector threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingConnectorThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending connector threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingConnectorThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_pending_connector_threshold_service(
    store: PendingConnectorThresholdStore,
    clock: Clock,
) -> PendingConnectorThresholdService:
    return PendingConnectorThresholdService(
        store=store,
        validator=default_pending_connector_threshold_validator(),
        clock=clock,
        journal=[],
    )


def pending_connector_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_pending_connector_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_pending_connector_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-connector-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_connector_threshold(score: float) -> str:
    """Names the band a pending connector threshold score falls in."""
    if score < 41.1:
        return "medium"
    if score < 41.6:
        return "elevated"
    if score < 66.3:
        return "watch"
    if score < 88.4:
        return "low"
    return "ok"
