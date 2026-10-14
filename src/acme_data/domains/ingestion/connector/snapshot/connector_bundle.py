"""Connector bundles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorBundleStatus(StrEnum):
    """Where a connector bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConnectorBundle:
    """One connector bundle, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    locale: str
    amount: float
    reviewer: str
    threshold: float
    sample_rate: float
    archived: bool
    status: ConnectorBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorBundleStatus) -> bool:
        match self.status:
            case ConnectorBundleStatus.CREATED:
                return next_ == ConnectorBundleStatus.VALIDATED or next_ == ConnectorBundleStatus.RETIRED
            case ConnectorBundleStatus.VALIDATED:
                return next_ == ConnectorBundleStatus.PUBLISHED or next_ == ConnectorBundleStatus.RETIRED
            case ConnectorBundleStatus.PUBLISHED:
                return next_ == ConnectorBundleStatus.RETIRED
        return False

    def move_to(self, next_: ConnectorBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(self.sample_rate * self.amount, 2)

    def copy(self) -> ConnectorBundle:
        return ConnectorBundle(
            code=self.code,
            label=self.label,
            channel=self.channel,
            locale=self.locale,
            amount=self.amount,
            reviewer=self.reviewer,
            threshold=self.threshold,
            sample_rate=self.sample_rate,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_connector_bundle(code: str, label: str) -> ConnectorBundle:
    """Starts a connector bundle in status created."""
    return ConnectorBundle(
        code=code,
        label=label,
        channel="",
        locale="",
        amount=0.0,
        reviewer="",
        threshold=0.0,
        sample_rate=0.0,
        archived=False,
        status=ConnectorBundleStatus.CREATED,
    )


class ConnectorBundleRule(Protocol):
    """A rule a connector bundle must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorBundle) -> list[str]: ...


@dataclass
class ConnectorBundleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorBundle) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorBundleRequiredChannelRule:
    message: str

    def check(self, item: ConnectorBundle) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorBundleRequiredLocaleRule:
    message: str

    def check(self, item: ConnectorBundle) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorBundleLocaleLengthRule:
    max_length: int

    def check(self, item: ConnectorBundle) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorBundleRequiredLabelRule:
    message: str

    def check(self, item: ConnectorBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorBundleValidator:
    """Runs every rule of a connector bundle."""

    rules: list[ConnectorBundleRule]

    def validate(self, item: ConnectorBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_bundle_validator() -> ConnectorBundleValidator:
    return ConnectorBundleValidator(
        rules=[ConnectorBundleSampleRateRangeRule(min=0.1, max=1045.4), ConnectorBundleRequiredChannelRule(message="connector bundle needs this field"), ConnectorBundleRequiredLocaleRule(message="connector bundle needs this field"), ConnectorBundleLocaleLengthRule(max_length=32), ConnectorBundleRequiredLabelRule(message="connector bundle needs an entry")],
    )


class ConnectorBundleStore(Protocol):
    """Keeps connector bundles by code."""

    def find(self, code: str) -> ConnectorBundle | None: ...

    def save(self, item: ConnectorBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorBundle]: ...


@dataclass
class MemoryConnectorBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorBundle]
    order: list[str]

    def find(self, code: str) -> ConnectorBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorBundle) -> None:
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

    def list(self) -> list[ConnectorBundle]:
        out: list[ConnectorBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_bundle_store() -> ConnectorBundleStore:
    return MemoryConnectorBundleStore(items={}, order=[])


@dataclass
class CachedConnectorBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorBundleStore
    entries: dict[str, ConnectorBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorBundle]:
        return self.inner.list()


def new_cached_connector_bundle_store(
    inner: MemoryConnectorBundleStore,
    ttl: int,
    clock: Clock,
) -> ConnectorBundleStore:
    return CachedConnectorBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorBundleQuery:
    """Selects connector bundles. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorBundle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorBundle]) -> list[ConnectorBundle]:
        matched: list[ConnectorBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_bundles(store: ConnectorBundleStore, query: ConnectorBundleQuery) -> list[ConnectorBundle]:
    return query.apply(store.list())


class ConnectorBundleStep(Protocol):
    """One step of the connector bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorBundle, value: float) -> float: ...


@dataclass
class RoundingConnectorBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapConnectorBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelConnectorBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ConnectorBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConnectorBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConnectorBundleEngine:
    """Runs the connector bundle steps in order and keeps a trace of each."""

    steps: list[ConnectorBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorBundle) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_bundle_engine() -> ConnectorBundleEngine:
    return ConnectorBundleEngine(
        steps=[RoundingConnectorBundleAdjuster(step=0.5), CapConnectorBundleAdjuster(cap=45801.0), ChannelConnectorBundleAdjuster(factors={"east": 0.99, "west": 0.88}), TieredConnectorBundleAdjuster(bounds=[582.0, 1269.0, 4897.0], rates=[1.14, 0.84, 1.18])],
        trace=[],
        floor=2.7,
        ceiling=63609.1,
    )


@dataclass
class ConnectorBundleView:
    """How screens and exports show a connector bundle."""

    code: str
    label: str
    channel: str
    locale: str
    amount: str
    reviewer_text: str
    threshold: str
    sample_rate_text: str
    archived: str
    status_label: str


def to_connector_bundle_view(item: ConnectorBundle) -> ConnectorBundleView:
    return ConnectorBundleView(
        code=truncate(item.code, 64),
        label=item.label,
        channel=truncate(item.channel, 64),
        locale=item.locale,
        amount=format(item.amount, ".2f"),
        reviewer_text=truncate(item.reviewer, 40),
        threshold=format(item.threshold, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_connector_bundle_views(items: list[ConnectorBundle]) -> list[ConnectorBundleView]:
    views: list[ConnectorBundleView] = []
    for item in items:
        views.append(to_connector_bundle_view(item))
    return views


def sum_connector_bundle_view(view: ConnectorBundleView) -> float:
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_amount + parsed_threshold + parsed_sample_rate


@dataclass
class ConnectorBundleReport:
    """Totals of connector bundles by channel."""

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


def build_connector_bundle_report(title: str, items: list[ConnectorBundle], clock: Clock) -> ConnectorBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_connector_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_connector_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def connector_bundle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def connector_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
