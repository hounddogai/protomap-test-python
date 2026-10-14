"""Fallback connector variances: the record, its validation rules, stores, views, reports, workflow, and policies.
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


class FallbackConnectorVarianceStatus(StrEnum):
    """Where a fallback connector variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackConnectorVariance:
    """One fallback connector variance, with what the planners need to act on it."""

    code: str
    name: str
    ratio: float
    visible: bool
    freshness_hours: int
    null_ratio: float
    owner_team: str
    notes: str
    locale: str
    model_id: str
    status: FallbackConnectorVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConnectorVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackConnectorVarianceStatus) -> bool:
        match self.status:
            case FallbackConnectorVarianceStatus.IDLE:
                match next_:
                    case FallbackConnectorVarianceStatus.WARMING | FallbackConnectorVarianceStatus.READY:
                        return True
                return False
            case FallbackConnectorVarianceStatus.WARMING:
                return next_ == FallbackConnectorVarianceStatus.STOPPED
            case FallbackConnectorVarianceStatus.READY:
                return next_ == FallbackConnectorVarianceStatus.DRAINING or next_ == FallbackConnectorVarianceStatus.STOPPED
            case FallbackConnectorVarianceStatus.DRAINING:
                return next_ == FallbackConnectorVarianceStatus.STOPPED
        return False

    def move_to(self, next_: FallbackConnectorVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback connector variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(self.ratio - float(self.freshness_hours), 2)

    def copy(self) -> FallbackConnectorVariance:
        return FallbackConnectorVariance(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            notes=self.notes,
            locale=self.locale,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_connector_variance(code: str, name: str) -> FallbackConnectorVariance:
    """Starts a fallback connector variance in status idle."""
    return FallbackConnectorVariance(
        code=code,
        name=name,
        ratio=0.0,
        visible=False,
        freshness_hours=0,
        null_ratio=0.0,
        owner_team="",
        notes="",
        locale="",
        model_id="",
        status=FallbackConnectorVarianceStatus.IDLE,
    )


class FallbackConnectorVarianceRule(Protocol):
    """A rule a fallback connector variance must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConnectorVariance) -> list[str]: ...


@dataclass
class FallbackConnectorVarianceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: FallbackConnectorVariance) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackConnectorVarianceNotesLengthRule:
    max_length: int

    def check(self, item: FallbackConnectorVariance) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConnectorVarianceRatioRangeRule:
    min: float
    max: float

    def check(self, item: FallbackConnectorVariance) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackConnectorVarianceCodeLengthRule:
    max_length: int

    def check(self, item: FallbackConnectorVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConnectorVarianceRequiredCodeRule:
    message: str

    def check(self, item: FallbackConnectorVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConnectorVarianceValidator:
    """Runs every rule of a fallback connector variance."""

    rules: list[FallbackConnectorVarianceRule]

    def validate(self, item: FallbackConnectorVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackConnectorVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConnectorVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_connector_variance_validator() -> FallbackConnectorVarianceValidator:
    return FallbackConnectorVarianceValidator(
        rules=[FallbackConnectorVarianceFreshnessHoursRangeRule(min=32, max=86400), FallbackConnectorVarianceNotesLengthRule(max_length=16), FallbackConnectorVarianceRatioRangeRule(min=7.3, max=4393.9), FallbackConnectorVarianceCodeLengthRule(max_length=120), FallbackConnectorVarianceRequiredCodeRule(message="fallback connector variance needs a value")],
    )


class FallbackConnectorVarianceStore(Protocol):
    """Keeps fallback connector variances by code."""

    def find(self, code: str) -> FallbackConnectorVariance | None: ...

    def save(self, item: FallbackConnectorVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackConnectorVariance]: ...


@dataclass
class MemoryFallbackConnectorVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackConnectorVariance]
    order: list[str]

    def find(self, code: str) -> FallbackConnectorVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackConnectorVariance) -> None:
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

    def list(self) -> list[FallbackConnectorVariance]:
        out: list[FallbackConnectorVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_connector_variance_store() -> FallbackConnectorVarianceStore:
    return MemoryFallbackConnectorVarianceStore(items={}, order=[])


@dataclass
class CachedFallbackConnectorVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackConnectorVarianceStore
    entries: dict[str, FallbackConnectorVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackConnectorVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackConnectorVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackConnectorVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackConnectorVariance]:
        return self.inner.list()


def new_cached_fallback_connector_variance_store(
    inner: MemoryFallbackConnectorVarianceStore,
    ttl: int,
    clock: Clock,
) -> FallbackConnectorVarianceStore:
    return CachedFallbackConnectorVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackConnectorVarianceQuery:
    """Selects fallback connector variances. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackConnectorVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackConnectorVariance]) -> list[FallbackConnectorVariance]:
        matched: list[FallbackConnectorVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_connector_variances(
    store: FallbackConnectorVarianceStore,
    query: FallbackConnectorVarianceQuery,
) -> list[FallbackConnectorVariance]:
    return query.apply(store.list())


@dataclass
class FallbackConnectorVarianceView:
    """How screens and exports show a fallback connector variance."""

    code_text: str
    name: str
    ratio: str
    visible_text: str
    freshness_hours_text: str
    null_ratio_text: str
    owner_team: str
    notes_text: str
    locale_text: str
    model_id: str
    status_label: str


def to_fallback_connector_variance_view(item: FallbackConnectorVariance) -> FallbackConnectorVarianceView:
    return FallbackConnectorVarianceView(
        code_text=item.code,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        visible_text=f"{item.visible}",
        freshness_hours_text=str(item.freshness_hours),
        null_ratio_text=format(item.null_ratio, ".2f"),
        owner_team=item.owner_team,
        notes_text=item.notes,
        locale_text=item.locale,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_connector_variance_views(
    items: list[FallbackConnectorVariance],
) -> list[FallbackConnectorVarianceView]:
    views: list[FallbackConnectorVarianceView] = []
    for item in items:
        views.append(to_fallback_connector_variance_view(item))
    return views


def sum_fallback_connector_variance_view(view: FallbackConnectorVarianceView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_ratio + float(parsed_freshness_hours) + parsed_null_ratio


@dataclass
class FallbackConnectorVarianceReport:
    """Totals of fallback connector variances by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_fallback_connector_variance_report(
    title: str,
    items: list[FallbackConnectorVariance],
    clock: Clock,
) -> FallbackConnectorVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackConnectorVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackConnectorVarianceService:
    """Moves fallback connector variances through their life cycle and keeps a journal of what it did."""

    store: FallbackConnectorVarianceStore
    validator: FallbackConnectorVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback connector variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackConnectorVarianceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback connector variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackConnectorVarianceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_fallback_connector_variance_service(
    store: FallbackConnectorVarianceStore,
    clock: Clock,
) -> FallbackConnectorVarianceService:
    return FallbackConnectorVarianceService(
        store=store,
        validator=default_fallback_connector_variance_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_connector_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_connector_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def fallback_connector_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_fallback_connector_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-connector-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
